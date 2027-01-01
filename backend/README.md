# Backend (Python 3.12 + FastAPI)

## 虚拟环境与依赖安装（Windows PowerShell）

推荐直接使用根目录一键脚本 `scripts/setup.ps1`，或手动执行：

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 本地启动

```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload
```

## 运行单元测试

```powershell
cd backend
.\.venv\Scripts\pytest.exe
```

## 配置文件说明

启动时默认读取 `config/config.yaml`；若该文件尚未创建，系统会自动回退读取 `config/config.example.yaml` 并在 `/api/health` 中标记 `using_example_fallback: true`。
