# EventSnap — Project Rules

## Version Numbering

- The app version is defined as `APP_VERSION` at the top of `app.py` (line ~19).
- **Every time any `.py` file in this project is modified, increment `APP_VERSION` by 0.1** (e.g. 5.0 → 5.1 → 5.2 …).
- The version is displayed on the login page subtitle for both EventSnap and HomeSnap modes.
- When incrementing, round to one decimal place (e.g. after 5.9 comes 6.0).

## Python Runtime

- The Python environment is located at `C:\ProgramData\anaconda3`.
- When executing Python commands, use the Python executable in this directory (e.g. `C:\ProgramData\anaconda3\python.exe`).
