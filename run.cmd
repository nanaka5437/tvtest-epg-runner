@echo off
rem Start the tray application without a console window.
start "" /d "%~dp0" pythonw -m tvtest_epg_runner %*
