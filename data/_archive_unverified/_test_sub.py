import subprocess
result = subprocess.run(
    [r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe",
     "-c", "import FreeCAD; print('FC OK')"],
    capture_output=True, text=True, timeout=30
)
print("returncode:", result.returncode)
print("stdout:", repr(result.stdout))
print("stderr:", repr(result.stderr[:200] if result.stderr else ""))
