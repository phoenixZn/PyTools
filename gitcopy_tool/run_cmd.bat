@echo off
setlocal
cd /d "%~dp0"
python "gitcopy_cmd.py" %*
endlocal
