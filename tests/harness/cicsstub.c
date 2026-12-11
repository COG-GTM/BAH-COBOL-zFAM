/*
 * Minimal CICS stand-in for running translated zFAM COBOL programs under
 * GnuCOBOL.  Called as CICSSTUB(DFHEIBLK, command, option, argument, ...).
 * The request is described by environment variables:
 *   ZT_LOG          file that receives one line per CICS command
 *   ZT_PATH         request path returned by WEB EXTRACT
 *   ZT_AUTH         NONE (AUTHENTICATE(NO)) or BASIC
 *   ZT_USERID       user ID returned by ASSIGN USERID
 *   ZT_HDR_<name>   value of HTTP header <name>
 *   ZT_DOC_<name>   file holding document template <name>
 *   ZT_KEYS         comma separated keys in the KEY store
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libcob.h>

enum { NORMAL = 0, NOTFND = 13, ENDFILE = 20, LENGERR = 22,
       TEMPLATERR = 37, NOAUTHENTIC = 5, BASICAUTH = 6 };

#define APPEND(...) \
    snprintf(logline + strlen(logline), sizeof logline - strlen(logline), \
             __VA_ARGS__)

static char document[65536];
static int document_length;
static char keys[64][256];
static int key_count, key_next, key_store_deleted;

static void text(int n, char *buf, size_t size)
{
    int len = cob_get_param_size(n);
    if ((size_t)len >= size)
        len = (int)size - 1;
    memcpy(buf, cob_get_param_data(n), len);
    while (len > 0 && (buf[len - 1] == ' ' || buf[len - 1] == '\0'))
        len--;
    buf[len] = '\0';
}

static int option(const char *name)
{
    char buf[17];
    for (int n = 3; n < cob_get_num_params(); n += 2) {
        text(n, buf, sizeof buf);
        if (strcmp(buf, name) == 0)
            return n + 1;
    }
    return 0;
}

static long get_int(int n)
{
    void *p = cob_get_param_data(n);
    return cob_get_param_size(n) == 2 ? *(short *)p : *(int *)p;
}

static void set_int(int n, long value)
{
    void *p = cob_get_param_data(n);
    if (cob_get_param_size(n) == 2)
        *(short *)p = (short)value;
    else
        *(int *)p = (int)value;
}

static void set_text(int n, const char *value, char pad)
{
    int size = cob_get_param_size(n), len = (int)strlen(value);
    char *p = cob_get_param_data(n);
    memset(p, pad, size);
    memcpy(p, value, len < size ? len : size);
}

static void load_keys(void)
{
    char *env = getenv("ZT_KEYS"), buf[4096], *tok;
    key_count = 0;
    if (!env)
        return;
    strncpy(buf, env, sizeof buf - 1);
    buf[sizeof buf - 1] = '\0';
    for (tok = strtok(buf, ","); tok && key_count < 64;
         tok = strtok(NULL, ","))
        strcpy(keys[key_count++], tok);
}

static int load_document(const char *name)
{
    char var[600], line[512];
    FILE *f;
    snprintf(var, sizeof var, "ZT_DOC_%s", name);
    document_length = 0;
    if (!getenv(var) || !(f = fopen(getenv(var), "r")))
        return TEMPLATERR;
    /* CICS drops trailing blanks of each template record (APPENDCRLF) */
    while (fgets(line, sizeof line, f)) {
        int len = (int)strcspn(line, "\r\n");
        while (len > 0 && line[len - 1] == ' ')
            len--;
        memcpy(document + document_length, line, len);
        document_length += len;
        memcpy(document + document_length, "\r\n", 2);
        document_length += 2;
    }
    fclose(f);
    return NORMAL;
}

int CICSSTUB(void *eib, ...)
{
    char command[32], buf[512], logline[1024] = "";
    int resp = NORMAL, n;
    FILE *log;

    text(2, command, sizeof command);
    snprintf(logline, sizeof logline, "%s", command);

    if (strcmp(command, "WEB READ") == 0) {
        char var[600], *value;
        text(option("HTTPHEADER"), buf, sizeof buf);
        snprintf(var, sizeof var, "ZT_HDR_%s", buf);
        if ((value = getenv(var)) != NULL) {
            int max = (int)get_int(option("VALUELENGTH"));
            int len = (int)strlen(value);
            memcpy(cob_get_param_data(option("VALUE")), value,
                   len < max ? len : max);
            set_int(option("VALUELENGTH"), len);
        } else
            resp = NOTFND;
    } else if (strcmp(command, "WEB EXTRACT") == 0) {
        const char *path = getenv("ZT_PATH") ? getenv("ZT_PATH")
            : "/datastore/zFAM/cc/div/BU_SBU/application/";
        if ((n = option("PATH")) != 0) {
            set_text(n, path, ' ');
            set_int(option("PATHLENGTH"), (long)strlen(path));
        }
    } else if (strcmp(command, "EXTRACT TCPIP") == 0) {
        const char *auth = getenv("ZT_AUTH") ? getenv("ZT_AUTH") : "NONE";
        set_int(option("AUTHENTICATE"),
                strcmp(auth, "BASIC") == 0 ? BASICAUTH : NOAUTHENTIC);
    } else if (strcmp(command, "ASSIGN") == 0) {
        if ((n = option("USERID")) != 0)
            set_text(n, getenv("ZT_USERID") ? getenv("ZT_USERID")
                     : "CICSUSER", ' ');
    } else if (strcmp(command, "DOCUMENT CREATE") == 0) {
        document_length = 0;
        if ((n = option("TEMPLATE")) != 0) {
            text(n, buf, sizeof buf);
            resp = load_document(buf);
            APPEND(" TEMPLATE=%s", buf);
        }
    } else if (strcmp(command, "DOCUMENT RETRIEVE") == 0) {
        int max = (int)get_int(option("MAXLENGTH"));
        memcpy(cob_get_param_data(option("INTO")), document,
               document_length < max ? document_length : max);
        if (document_length > max)
            resp = LENGERR;
        set_int(option("LENGTH"),
                document_length < max ? document_length : max);
    } else if (strcmp(command, "STARTBR") == 0) {
        load_keys();
        key_next = 0;
        resp = key_count ? NORMAL : NOTFND;
    } else if (strcmp(command, "READNEXT") == 0) {
        if (key_next < key_count) {
            set_text(option("INTO"), "", '\0');
            set_text(option("RIDFLD"), keys[key_next], '\0');
            memcpy(cob_get_param_data(option("INTO")), keys[key_next],
                   strlen(keys[key_next]));
            APPEND(" KEY=%s",
                     keys[key_next]);
            key_next++;
        } else
            resp = ENDFILE;
    } else if (strcmp(command, "DELETE") == 0) {
        char file[16];
        text(option("FILE"), file, sizeof file);
        APPEND(" FILE=%s", file);
        if (strstr(file, "KEY")) {
            text(option("RIDFLD"), buf, sizeof buf);
            APPEND(" KEY=%s", buf);
            key_store_deleted = 1;
        } else {
            resp = key_store_deleted ? NORMAL : NOTFND;
            key_store_deleted = 0;
        }
    } else if (strcmp(command, "XCTL") == 0) {
        text(option("PROGRAM"), buf, sizeof buf);
        APPEND(" PROGRAM=%s", buf);
        if ((n = option("COMMAREA")) != 0) {
            memcpy(buf, cob_get_param_data(n), 5);
            buf[5] = '\0';
            APPEND(" COMMAREA=%s", buf);
        }
    } else if (strcmp(command, "WEB SEND") == 0) {
        APPEND(" STATUSCODE=%ld",
                 get_int(option("STATUSCODE")));
    }

    if ((n = option("FILE")) != 0)
        memcpy((char *)eib + 12, cob_get_param_data(n), 8);
    *(int *)eib = resp;
    if ((n = option("RESP")) != 0)
        set_int(n, resp);

    if (getenv("ZT_LOG") && (log = fopen(getenv("ZT_LOG"), "a")) != NULL) {
        fprintf(log, "%s\n", logline);
        fclose(log);
    }
    return 0;
}
