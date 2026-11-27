@echo off
rem GastosBot Excel - compila el .exe y (si esta instalado Inno Setup 6) el instalador.
rem Uso: doble clic o "windows\build.bat" desde cualquier carpeta. Requiere Python 3.10+ en el PATH.
setlocal
cd /d "%~dp0\.."
set "BUILD_VENV=.venv-build"

if not exist "%BUILD_VENV%\Scripts\python.exe" (
  echo [1/5] Creando entorno virtual...
  python -m venv "%BUILD_VENV%" || goto :error
)
call "%BUILD_VENV%\Scripts\activate.bat" || goto :error

echo [2/5] Instalando dependencias...
python -m pip install --quiet --upgrade pip || goto :error
python -m pip install --quiet -r excel_tool\requirements.txt -r windows\requirements-build.txt || goto :error

echo [3/5] Compilando GastosBotExcel.exe...
pyinstaller --noconfirm --clean --distpath windows\dist --workpath windows\build windows\excel_builder.spec || goto :error

echo [4/5] Verificando el .exe con el CSV de ejemplo...
python windows\verificar_exe.py windows\dist\GastosBotExcel.exe || goto :error

echo [5/5] Creando el instalador...
for /f "delims=" %%v in ('python -c "import sys; sys.path.insert(0,'excel_tool'); import excel_builder; print(excel_builder.VERSION)"') do set "APPVER=%%v"
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" (
  "%ISCC%" /Qp /DAppVersion=%APPVER% windows\instalador.iss || goto :error
  echo Instalador: windows\dist_instalador\GastosBotExcel-Setup-%APPVER%.exe
) else (
  echo Inno Setup 6 no esta instalado: se omite el instalador. Descargalo en https://jrsoftware.org/isinfo.php
)
echo.
echo Listo: windows\dist\GastosBotExcel.exe
exit /b 0

:error
echo.
echo *** La compilacion fallo. Revisa los mensajes anteriores. ***
exit /b 1
