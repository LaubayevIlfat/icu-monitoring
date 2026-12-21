#!/usr/bin/env python3
"""Собирает soavtor-local.zip: python3 pack.py PAGE.html [куда]"""
import os, shutil, sys, zipfile
HERE = os.path.dirname(os.path.abspath(__file__))
page = os.path.abspath(sys.argv[1]); out = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else HERE)
d = os.path.join(out, "soavtor-local"); shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
for f in ("server.py", "shim.js", ".env.example", "start.bat", "start.sh", "README.md"):
    shutil.copy(os.path.join(HERE, f), d)
shutil.copy(page, os.path.join(d, "page.html"))
z = os.path.join(out, "soavtor-local.zip")
with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
    for f in sorted(os.listdir(d)):
        zf.write(os.path.join(d, f), "soavtor-local/" + f)
shutil.rmtree(d)
print(z, os.path.getsize(z), "bytes")
