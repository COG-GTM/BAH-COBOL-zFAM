"""Regression tests: range DELETE (zFAM003) and the zFAM HTTP listener must
require an authenticated RACF user with FAxxSD 'Delete' access.

zFAM003 is translated with harness/cics_translate.py, compiled with GnuCOBOL
and run against harness/cicsstub.c, which records every CICS command.

Run: python3 -m unittest discover tests
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS)
SOURCE = os.path.join(ROOT, 'Source')
HARNESS = os.path.join(TESTS, 'harness')
sys.path.insert(0, HARNESS)

import cics_translate  # noqa: E402

SD_HEADER = [
    'Basic Mode Read Only: yea',
    'Query Mode Read Only: nay',
    'User=xxxxxxxx,Access,0         1         2         3   |',
    'User=xxxxxxxx,Type  ,012345678901234567890123456789012 |',
    '                                                       |',
]

DESTRUCTIVE = ('STARTBR', 'READNEXT', 'DELETE', 'WEB OPEN', 'WEB CONVERSE')


def sd_entry(user, access, basic_mode):
    return ('User=%-8s,%-6s,%-33s' % (user, access, basic_mode)).ljust(55) \
        + '|'


@unittest.skipUnless(shutil.which('cobc'), 'GnuCOBOL (cobc) not installed')
class RangeDeleteAuthorizationTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.mkdtemp()
        program = os.path.join(cls.work, 'ZFAM003.cbl')
        with open(os.path.join(SOURCE, 'ZFAM003.cbl')) as src, \
                open(program, 'w') as dst:
            dst.write(cics_translate.translate(src.read()))
        cls.executable = os.path.join(cls.work, 'zfam003')
        subprocess.run(
            ['cobc', '-x', '-w', '-fstatic-call',
             '-fbinary-byteorder=native', '-I', SOURCE,
             '-o', cls.executable, os.path.join(HARNESS, 'ztdriver.cbl'),
             program, os.path.join(HARNESS, 'cicsstub.c')],
            check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work)

    def range_delete(self, auth='NONE', userid='CICSUSER', sd=None,
                     path='/datastore/zFAM/cc/div/BU_SBU/application/'):
        log = os.path.join(self.work, 'cics.log')
        if os.path.exists(log):
            os.remove(log)
        env = dict(os.environ, ZT_LOG=log, ZT_AUTH=auth, ZT_USERID=userid,
                   ZT_PATH=path, ZT_KEYS='K1,K2,K3',
                   **{'ZT_HDR_zFAM-RangeBegin': 'K1',
                      'ZT_HDR_zFAM-RangeEnd': 'K2',
                      'ZT_HDR_zFAM-RangeType': 'Generic'})
        dc_file = os.path.join(self.work, 'FA01DC')
        with open(dc_file, 'w') as f:
            f.write('type: AA\nhttp://partner.example.com:8080\n')
        env['ZT_DOC_FA01DC'] = dc_file
        if sd is not None:
            sd_file = os.path.join(self.work, 'FA01SD')
            with open(sd_file, 'w') as f:
                f.write('\n'.join(SD_HEADER + sd) + '\n')
            env['ZT_DOC_FA01SD'] = sd_file
        subprocess.run([self.executable], env=env, check=True, timeout=30)
        with open(log) as f:
            return f.read().splitlines()

    def assert_rejected(self, commands, reason):
        self.assertFalse(
            [c for c in commands if c.startswith(DESTRUCTIVE)],
            'range DELETE ran without authorization: %s' % commands)
        self.assertEqual(commands[-1],
                         'XCTL PROGRAM=ZFAM090 COMMAREA=401' + reason)

    def assert_deleted(self, commands):
        self.assertIn('DELETE FILE=FA01KEY KEY=K1', commands)
        self.assertIn('DELETE FILE=FA01KEY KEY=K2', commands)
        self.assertNotIn('DELETE FILE=FA01KEY KEY=K3', commands)
        self.assertIn('WEB SEND STATUSCODE=200', commands)

    def test_unauthenticated_request_is_rejected(self):
        sd = [sd_entry('CICSUSER', 'Delete', 'x')]
        self.assert_rejected(self.range_delete(auth='NONE', sd=sd), '01')

    def test_unauthenticated_request_without_fasd_is_rejected(self):
        self.assert_rejected(self.range_delete(auth='NONE'), '01')

    def test_authenticated_user_without_fasd_is_rejected(self):
        self.assert_rejected(
            self.range_delete(auth='BASIC', userid='RANGEDEL'), '02')

    def test_authenticated_user_not_in_fasd_is_rejected(self):
        sd = [sd_entry('OTHERUSR', 'Delete', 'x')]
        self.assert_rejected(
            self.range_delete(auth='BASIC', userid='RANGEDEL', sd=sd), '02')

    def test_authenticated_user_without_delete_access_is_rejected(self):
        sd = [sd_entry('RANGEDEL', 'Read', 'x'),
              sd_entry('RANGEDEL', 'Write', 'x'),
              sd_entry('RANGEDEL', 'Delete', ' x')]
        self.assert_rejected(
            self.range_delete(auth='BASIC', userid='RANGEDEL', sd=sd), '02')

    def test_authenticated_user_with_delete_access_deletes_range(self):
        sd = [sd_entry('RANGEDEL', 'Read', 'x'),
              sd_entry('RANGEDEL', 'delete', 'X')]
        commands = self.range_delete(auth='BASIC', userid='RANGEDEL', sd=sd)
        self.assertIn('WEB OPEN', commands)
        self.assert_deleted(commands)

    def test_user_id_match_is_case_sensitive_like_zfam001(self):
        sd = [sd_entry('rangedel', 'Delete', 'x')]
        self.assert_rejected(
            self.range_delete(auth='BASIC', userid='RANGEDEL', sd=sd), '02')

    def test_partner_data_center_replication_is_not_blocked(self):
        self.assert_deleted(self.range_delete(
            auth='NONE', path='/replicate/zFAM/cc/div/BU_SBU/application/'))


class ListenerAuthenticationTest(unittest.TestCase):

    def test_http_listener_requires_basic_authentication(self):
        with open(os.path.join(SOURCE, 'CSDZFAMN.rdo')) as f:
            definition = f.read()
        self.assertIn('TCPIPSERVICE(ZFAMNSSL)', definition)
        self.assertRegex(definition, r'\bAUTHENTICATE\(BASIC\)')

    def test_zfam090_status_table_size_matches_entries(self):
        with open(os.path.join(SOURCE, 'ZFAM090.cbl')) as f:
            source = f.read()
        array = source.split('02  STATUS-ARRAY.')[1].split('STATUS-TABLE')[0]
        entries = len(re.findall(r'PIC  9\(03\) VALUE', array))
        occurs = int(re.search(r'STATUS-TABLE REDEFINES STATUS-ARRAY '
                               r'OCCURS (\d+) TIMES', source).group(1))
        self.assertEqual(entries, occurs)
        self.assertIn("VALUE 'Range DELETE req'", array)
        self.assertIn("VALUE 'Range DELETE.  U'", array)


if __name__ == '__main__':
    unittest.main()
