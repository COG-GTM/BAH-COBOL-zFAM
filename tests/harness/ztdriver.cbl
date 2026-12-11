       IDENTIFICATION DIVISION.
       PROGRAM-ID. ZTDRIVER.
      *****************************************************************
      * Test driver: XCTL from zFAM002 to zFAM003 with its COMMAREA.  *
      *****************************************************************
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  ZFAM003-COMM-AREA.
           02  CA-TYPE            PIC  X(03) VALUE 'SDR'.
           02  CA-URI-FIELD-01    PIC  X(10) VALUE SPACES.
       PROCEDURE DIVISION.
           ACCEPT CA-URI-FIELD-01 FROM ENVIRONMENT 'ZT_URI_FIELD_01'.
           CALL 'ZFAM003' USING ZFAM003-COMM-AREA.
           STOP RUN.
