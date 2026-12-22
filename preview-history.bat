@echo off
rem Isolated learner demo. The temporary database is rebuilt each time.
call "%~dp0preview.bat" --history --port 8086 %*
