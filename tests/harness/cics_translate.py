"""Translate the EXEC CICS commands of a zFAM COBOL program into calls to
cicsstub.c so the program can be compiled and run by GnuCOBOL without CICS.

Each EXEC CICS block becomes
    CALL 'CICSSTUB' USING DFHEIBLK 'command' 'OPTION' argument ...
XCTL and RETURN end the program (GOBACK), as they do under CICS.
"""
import re
import sys

DFHRESP = {'NORMAL': 0, 'NOTFND': 13, 'INVREQ': 16, 'ENDFILE': 20,
           'LENGERR': 22}
DFHVALUE = {'IMMEDIATE': 1, 'DELETE': 2, 'HTTPS': 3, 'HTTP': 4,
            'NOAUTHENTIC': 5, 'BASICAUTH': 6}

EIB = """       01  DFHEIBLK.
           02  EIBRESP            PIC S9(08) COMP VALUE ZEROES.
           02  EIBRESP2           PIC S9(08) COMP VALUE ZEROES.
           02  EIBTRNID           PIC  X(04) VALUE 'FA01'.
           02  EIBDS              PIC  X(08) VALUE SPACES.
       01  ZT-NOARG               PIC  X(01) VALUE SPACES.
"""

OPTION = re.compile(r'([A-Z0-9-]+)\s*(?:\(([^()]*)\))?')
CONSTANT = re.compile(r'\b(DFHRESP|DFHVALUE)\s*\(\s*([A-Z0-9]+)\s*\)')


def constant(match):
    table = DFHRESP if match.group(1) == 'DFHRESP' else DFHVALUE
    return str(table[match.group(2)])


def call(block):
    words = OPTION.findall(block)
    command = []
    while words and not words[0][1] and words[0][0] not in (
            'NOHANDLE', 'GTEQ', 'DATAONLY', 'TIMESEP', 'DATESEP',
            'SRVCONVERT', 'NOSRVCONVERT', 'NOOUTCONVERT'):
        command.append(words.pop(0)[0])
    lines = ["           CALL 'CICSSTUB' USING DFHEIBLK",
             "                BY CONTENT '%-24s'" % ' '.join(command)]
    for name, arg in words:
        arg = ' '.join(arg.split())
        lines.append("                BY CONTENT '%-16s'" % name)
        if not arg:
            lines.append('                BY REFERENCE ZT-NOARG')
        elif arg.startswith('LENGTH OF '):
            lines.append('                BY CONTENT %s' % arg)
        else:
            lines.append('                BY REFERENCE %s' % arg)
    lines.append('           END-CALL')
    if command[0] in ('XCTL', 'RETURN'):
        lines.append('           GOBACK')
    return lines


def translate(source):
    out = []
    block = None
    for line in source.splitlines():
        line = line.rstrip('\r')
        if line[6:7] == '*' or line[7:].strip().startswith('CBL '):
            if line[6:7] == '*':
                out.append(line)
            continue
        text = line[7:72]
        if block is None and 'EXEC CICS' in text:
            before, text = text.split('EXEC CICS', 1)
            if before.strip():
                out.append(line[:7] + before.rstrip())
            block = ''
        if block is None:
            out.append(CONSTANT.sub(constant, line))
            if line[7:].strip() == 'WORKING-STORAGE SECTION.':
                out.extend(EIB.splitlines())
            continue
        if 'END-EXEC' in text:
            text, after = text.split('END-EXEC', 1)
            out.extend(call(block + ' ' + text))
            if after.strip():
                out[-1] += after.rstrip()
            block = None
        else:
            block += ' ' + text
    result = '\n'.join(out) + '\n'
    if re.search(r'LINKAGE SECTION\.\s+01\s+DFHCOMMAREA', result):
        result = result.replace('PROCEDURE DIVISION.',
                                'PROCEDURE DIVISION USING DFHCOMMAREA.', 1)
    return result


if __name__ == '__main__':
    with open(sys.argv[1]) as src, open(sys.argv[2], 'w') as dst:
        dst.write(translate(src.read()))
