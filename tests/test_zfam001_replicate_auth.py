"""Regression tests for the ZFAM001 /replicate and /deplicate authentication path.

ZFAM001 is HLASM for CICS, which cannot run here.  These tests interpret the
real instructions of Source/ZFAM001.asm from SY_0010 (WEB EXTRACT) until the
request either reaches an ER_ error routine or SY_0050 (FAxxSD load, which
leads to the Basic Mode and Query Mode security routines BM_0010/QS_0010).
CICS commands are stubbed.  BM_0010 and QS_0010 skip every security check
when W_PREFIX is X'FF', so W_PREFIX at SY_0050 decides whether security runs.

The CSD test renders Source/CSDFA##.rdo the way CONFIG and DEFFA## do (REXXREPL
string replacement) and checks the replication URIMAPs.
"""

import base64
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
ASM = os.path.join(ROOT, "Source", "ZFAM001.asm")

EBCDIC = "cp037"
CVDA = {"HTTP": 1, "HTTPS": 2}
NOTAUTH = 70
INSN_LEN = {"BASR": 2, "BCR": 2, "L": 4, "ST": 4, "LA": 4, "BC": 4,
            "MVI": 4, "CLI": 4, "CLC": 6, "MVC": 6, "OC": 6, "XC": 6}
VALID_USER, VALID_PASS = "ALICE", "SECRET1"


def read_text(path):
    with open(path, newline="") as handle:
        return handle.read().replace("\r\n", "\n").split("\n")


def split_operands(text):
    out, depth, quote = [], 0, False
    for i, ch in enumerate(text):
        if ch == "'":
            quote = not quote
        elif not quote and ch == "(":
            depth += 1
        elif not quote and ch == ")":
            depth -= 1
        elif not quote and depth == 0 and ch == " ":
            return text[:i]
        out.append(ch)
    return text


def parse_statements(lines):
    stmts, buf = [], ""
    for line in lines:
        if not buf and (not line or line.startswith("*")):
            continue
        body = line[:71]
        cont = len(line) >= 72 and line[71] != " "
        buf = buf + (body[15:].strip() + " " if buf else body.rstrip() + " ")
        if cont:
            continue
        text, buf = buf, ""
        label = text[:9].strip() if text[0] != " " else ""
        rest = text[9:].lstrip() if label else text.lstrip()
        parts = rest.split(None, 1)
        if not parts:
            stmts.append((label, "", "", text))
            continue
        op = parts[0]
        tail = parts[1] if len(parts) > 1 else ""
        operands = tail if op == "EXEC" else split_operands(tail)
        stmts.append((label, op, operands, text))
    return stmts


def define_storage(stmts):
    mem = {}
    for label, op, operands, _ in stmts:
        if not label or op not in ("DS", "DC"):
            continue
        m = re.match(r"(\d*)(CL|XL|PL|F|H|V)(\d*)(?:'(.*)'|\((.*)\))?$", operands)
        if not m:
            continue
        dup, typ, ln, val, _ = m.groups()
        dup = int(dup) if dup else 1
        if dup == 0:
            continue
        if typ in ("F", "V"):
            data = int(val).to_bytes(4, "big") if (typ == "F" and val) else bytes(4)
            mem[label] = bytearray(data * dup)
        elif typ == "H":
            mem[label] = bytearray(2 * dup)
        elif typ == "CL":
            size = int(ln)
            text = (val or "").ljust(size)[:size]
            mem[label] = bytearray(text.encode(EBCDIC) * dup)
        elif typ == "XL":
            size = int(ln)
            data = bytes.fromhex(val) if val else bytes(size)
            mem[label] = bytearray(data.rjust(size, b"\0") * dup)
        elif typ == "PL":
            mem[label] = bytearray(int(ln) * dup)
    for name in ("EIBRESP", "EIBRESP2"):
        mem[name] = bytearray(4)
    return mem


class Zfam001:
    def __init__(self):
        self.stmts = parse_statements(read_text(ASM))
        self.labels = {s[0]: i for i, s in enumerate(self.stmts) if s[0]}

    def fresh_storage(self):
        return define_storage(self.stmts)

    def operand(self, mem, text):
        m = re.match(r"=F'(-?\d+)'$", text)
        if m:
            return bytearray(int(m.group(1)).to_bytes(4, "big", signed=True)), 0, None
        m = re.match(r"=C'(.*)'$", text)
        if m:
            return bytearray(m.group(1).encode(EBCDIC)), 0, None
        m = re.match(r"DFHVALUE\((\w+)\)$", text)
        if m:
            return bytearray(CVDA[m.group(1)].to_bytes(4, "big")), 0, None
        m = re.match(r"(\w+)(?:\+(\d+))?(?:\((\d+)\))?$", text)
        if not m or m.group(1) not in mem:
            raise AssertionError("unsupported operand %r" % text)
        return mem[m.group(1)], int(m.group(2) or 0), (int(m.group(3)) if m.group(3) else None)

    def run(self, mem, scheme, method, path, tcpips="ZFAMNSSL", auth=None,
            extract_tcpip_resp=0, extract_resp2=0):
        calls = {"verify": None, "extract_tcpip": 0}
        pc, cc = self.labels["SY_0010"], 0
        for _ in range(2000):
            label, op, operands, text = self.stmts[pc]
            if label == "SY_0050":
                return "SY_0050", calls
            if label.startswith("ER_"):
                return label, calls
            nxt = pc + 1
            ops = [o for o in re.split(r",(?![^(]*\))", operands)] if op != "EXEC" else []
            if op in ("CLC", "MVC", "OC", "XC"):
                b1, o1, l1 = self.operand(mem, ops[0])
                b2, o2, _ = self.operand(mem, ops[1])
                n = l1 or len(b1) - o1
                left, right = bytes(b1[o1:o1 + n]), bytes(b2[o2:o2 + n])
                if op == "CLC":
                    cc = 0 if left == right else (1 if left < right else 2)
                elif op == "MVC":
                    b1[o1:o1 + n] = right
                else:
                    res = bytes((a | b) if op == "OC" else (a ^ b) for a, b in zip(left, right))
                    b1[o1:o1 + n] = res
                    cc = 0 if not any(res) else 1
            elif op in ("CLI", "MVI"):
                b1, o1, _ = self.operand(mem, ops[0])
                m = re.match(r"([XC])'(.*)'$", ops[1])
                imm = bytes.fromhex(m.group(2)) if m.group(1) == "X" else m.group(2).encode(EBCDIC)
                if op == "MVI":
                    b1[o1] = imm[0]
                else:
                    cc = 0 if b1[o1] == imm[0] else (1 if b1[o1] < imm[0] else 2)
            elif op == "BC":
                mask = int(ops[0][2:-1], 2)
                if mask & (8 >> cc):
                    target = ops[1]
                    if target.startswith("*+"):
                        skip, nxt = int(target[2:]), pc
                        while skip > 0:
                            skip -= INSN_LEN[self.stmts[nxt][1]]
                            nxt += 1
                    else:
                        nxt = self.labels[target]
            elif op == "BASR":
                self.zdecode(mem)
            elif op == "EXEC":
                self.cics(mem, operands, calls, scheme, method, path, tcpips, auth,
                          extract_tcpip_resp, extract_resp2)
            elif op in ("DS", "LA", "ST", "L", "USING", "DROP", ""):
                pass
            else:
                raise AssertionError("unsupported instruction: %s" % text)
            pc = nxt
        raise AssertionError("no terminal state reached")

    @staticmethod
    def put(mem, name, text):
        size = len(mem[name])
        mem[name][:] = text.ljust(size)[:size].encode(EBCDIC)

    @staticmethod
    def word(mem, name, value):
        mem[name][:] = value.to_bytes(4, "big")

    def cics(self, mem, cmd, calls, scheme, method, path, tcpips, auth, extract_resp,
             extract_resp2):
        if cmd.startswith("CICS WEB WRITE"):
            return
        if cmd.startswith("CICS WEB EXTRACT"):
            self.word(mem, "W_SCHEME", CVDA[scheme])
            self.put(mem, "W_METHOD", method)
            self.put(mem, "W_PATH", path)
            self.word(mem, "L_QUERY", 0)
            self.word(mem, "EIBRESP", 0)
            self.word(mem, "EIBRESP2", extract_resp2)
        elif cmd.startswith("CICS EXTRACT TCPIP"):
            calls["extract_tcpip"] += 1
            field = re.search(r"TCPIPSERVICE\((\w+)\)", cmd).group(1)
            self.put(mem, field, tcpips)
            self.word(mem, "EIBRESP", extract_resp)
            self.word(mem, "EIBRESP2", 0)
        elif cmd.startswith("CICS WEB READ HTTPHEADER"):
            if auth is None:
                self.word(mem, "EIBRESP", 13)
            else:
                self.word(mem, "EIBRESP", 0)
                self.put(mem, "A_VALUE", auth)
                self.word(mem, "V_LENGTH", len(auth))
        elif cmd.startswith("CICS VERIFY"):
            user = mem["C_USER"].decode(EBCDIC).strip()
            pw = mem["C_PASS"].decode(EBCDIC).strip()
            calls["verify"] = user
            ok = (user, pw) == (VALID_USER, VALID_PASS)
            self.word(mem, "EIBRESP", 0 if ok else NOTAUTH)
        else:
            raise AssertionError("unsupported CICS command: %s" % cmd)

    def zdecode(self, mem):
        encoded = mem["C_ECODE"].decode(EBCDIC).strip()
        try:
            user, pw = base64.b64decode(encoded).decode().split(":", 1)
        except Exception:
            self.put(mem, "C_RC", "08")
            return
        self.put(mem, "C_USER", user.lower())
        self.put(mem, "C_PASS", pw)
        self.put(mem, "C_RC", "00")


def basic(user, pw):
    return "Basic " + base64.b64encode(("%s:%s" % (user, pw)).encode()).decode()


PATH_TAIL = "/zFAM/US/ALL/devops/sessionData/12345"
DATA_PORTS = (("HTTP", "ZFAMNSSL"), ("HTTPS", "ZFAMSSL"))
METHODS = ("GET", "POST", "PUT", "DELETE")


class ReplicateAuthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prog = Zfam001()

    def storage(self, stale):
        mem = self.prog.fresh_storage()
        if stale:
            mem["W_PREFIX"][0] = 0xFF
            Zfam001.put(mem, "C_USER", VALID_USER)
            Zfam001.put(mem, "C_USERID", VALID_USER)
            Zfam001.put(mem, "C_PASS", VALID_PASS)
        return mem

    def test_partner_paths_rejected_on_data_ports(self):
        for scheme, svc in DATA_PORTS:
            for prefix in ("/replicate", "/deplicate"):
                for method in METHODS:
                    for stale in (False, True):
                        with self.subTest(svc=svc, prefix=prefix, method=method, stale=stale):
                            mem = self.storage(stale)
                            end, calls = self.prog.run(mem, scheme, method, prefix + PATH_TAIL, svc)
                            self.assertTrue(end.startswith("ER_401"),
                                            "%s %s on %s reached %s with W_PREFIX=%02X"
                                            % (method, prefix, svc, end, mem["W_PREFIX"][0]))
                            self.assertNotEqual(mem["W_PREFIX"][0], 0xFF)

    def test_replicate_rejected_when_extract_tcpip_fails(self):
        mem = self.storage(False)
        end, _ = self.prog.run(mem, "HTTP", "PUT", "/replicate" + PATH_TAIL, "ZFAMREPL",
                               extract_tcpip_resp=16)
        self.assertTrue(end.startswith("ER_401"), end)
        self.assertNotEqual(mem["W_PREFIX"][0], 0xFF)

    def test_partner_path_length_exceeded_still_rejected(self):
        for prefix in ("/replicate", "/deplicate"):
            with self.subTest(prefix=prefix):
                mem = self.storage(False)
                end, _ = self.prog.run(mem, "HTTP", "PUT", prefix + PATH_TAIL, "ZFAMREPL",
                                       extract_resp2=30)
                self.assertEqual(end, "ER_41402")

    def test_replicate_on_replication_service_still_trusted(self):
        for method in METHODS:
            with self.subTest(method=method):
                mem = self.storage(False)
                end, calls = self.prog.run(mem, "HTTP", method, "/replicate" + PATH_TAIL, "ZFAMREPL")
                self.assertEqual(end, "SY_0050")
                self.assertEqual(calls["extract_tcpip"], 1)
                self.assertEqual(mem["W_PREFIX"][0], 0xFF)

    def test_deplicate_on_replication_service_has_no_stale_user(self):
        mem = self.storage(True)
        end, _ = self.prog.run(mem, "HTTP", "DELETE", "/deplicate" + PATH_TAIL, "ZFAMREPL")
        self.assertEqual(end, "SY_0050")
        self.assertNotEqual(mem["W_PREFIX"][0], 0xFF)
        self.assertNotEqual(mem["C_USER"].decode(EBCDIC).strip(), VALID_USER)
        self.assertNotEqual(mem["C_PASS"].decode(EBCDIC).strip(), VALID_PASS)

    def test_datastore_never_inherits_stale_replicate_flag(self):
        for scheme, svc in DATA_PORTS:
            with self.subTest(svc=svc):
                mem = self.storage(True)
                end, _ = self.prog.run(mem, scheme, "GET", "/datastore" + PATH_TAIL, svc,
                                       auth=basic(VALID_USER, VALID_PASS))
                self.assertEqual(end, "SY_0050")
                self.assertNotEqual(mem["W_PREFIX"][0], 0xFF)

    def test_datastore_https_basic_auth_unchanged(self):
        cases = ((None, "ER_40101", None),
                 (basic(VALID_USER, "WRONG"), "ER_40103", VALID_USER),
                 (basic(VALID_USER, VALID_PASS), "SY_0050", VALID_USER))
        for auth, expected, verified in cases:
            with self.subTest(expected=expected):
                mem = self.storage(False)
                end, calls = self.prog.run(mem, "HTTPS", "GET", "/datastore" + PATH_TAIL,
                                           "ZFAMSSL", auth=auth)
                self.assertEqual(end, expected)
                self.assertEqual(calls["verify"], verified)
                self.assertNotEqual(mem["W_PREFIX"][0], 0xFF)


def rexxrepl(lines, strings):
    pairs = []
    for s in strings:
        words = s.split()
        if not words or words[0].startswith("*"):
            continue
        pairs.append((words[0], words[1] if len(words) > 1 else ""))
    out = []
    for rec in lines:
        for old, new in pairs:
            prev = -1
            while True:
                pos = rec.find(old)
                if pos < 0 or pos == prev:
                    break
                prev = pos
                rec = rec[:pos] + new + rec[pos + len(old):]
        out.append(rec)
    return out


def instream_strings(jcl_lines):
    start = next(i for i, l in enumerate(jcl_lines) if l.startswith("//SYSUT1    DD *"))
    end = next(i for i in range(start + 1, len(jcl_lines)) if jcl_lines[i].startswith("/*"))
    return jcl_lines[start + 1:end]


def urimaps(rdo_lines):
    defs, current = {}, None
    for line in rdo_lines:
        m = re.match(r"\s*DEFINE\s+(\w+)\((\S+?)\)", line)
        if m:
            current = (m.group(1), m.group(2))
            defs[current] = ""
        if current:
            defs[current] += " " + line.strip()
    return {name: text for (kind, name), text in defs.items() if kind == "URIMAP"}


class ReplicationUrimapTest(unittest.TestCase):
    def test_replication_urimaps_bound_to_replication_service(self):
        config = read_text(os.path.join(ROOT, "Source", "CONFIG.txt"))
        deffa = rexxrepl(read_text(os.path.join(ROOT, "JCL", "DEFFA##.jcl")), config)
        csd = rexxrepl(read_text(os.path.join(ROOT, "Source", "CSDFA##.rdo")),
                       instream_strings(deffa))
        maps = urimaps(csd)
        for name in ("FA00R", "FA00D"):
            with self.subTest(urimap=name):
                self.assertIn("TCPIPSERVICE(ZFAMREPL)", maps[name])
                self.assertIn("SCHEME(HTTP)", maps[name])
                self.assertNotIn("@", maps[name])
        self.assertNotIn("TCPIPSERVICE(", maps["FA00"])


if __name__ == "__main__":
    unittest.main()
