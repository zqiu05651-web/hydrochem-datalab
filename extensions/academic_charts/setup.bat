@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title HydroChem 学术图件扩展 - 安装

echo ============================================================
echo  HydroChem 学术图件扩展（WQChartPy）安装
echo  本脚本只在本目录内建立独立 .venv 并安装依赖，
echo  不会改动 HydroChem 主程序的 Python 环境。
echo ============================================================
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    set "PYCMD=py -3"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PYCMD=python"
    ) else (
        echo [错误] 未找到 Python。请先安装 Python 3.10 以上版本（https://www.python.org/），
        echo        安装时勾选 "Add python.exe to PATH"，然后重新运行本脚本。
        pause
        exit /b 1
    )
)

if exist ".venv\Scripts\python.exe" (
    echo 已检测到 .venv，跳过创建。如需重装请先删除 .venv 文件夹。
) else (
    echo 正在创建虚拟环境 .venv ...
    %PYCMD% -m venv .venv
    if errorlevel 1 (
        echo [错误] 虚拟环境创建失败。
        pause
        exit /b 1
    )
)

echo 正在安装依赖（wqchartpy / matplotlib / pandas / numpy，首次约需数分钟）...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络后重试。
    pause
    exit /b 1
)

echo 正在自检 ...
".venv\Scripts\python.exe" -c "import wqchartpy, matplotlib, pandas, numpy; print('自检通过: wqchartpy / matplotlib / pandas / numpy 均可导入')"
if errorlevel 1 (
    echo [错误] 自检失败，扩展尚不可用。
    pause
    exit /b 1
)

echo.
echo 安装完成。回到 HydroChem 结果页，「学术图件（论文用）」将显示“已就绪”。
pause
endlocal
