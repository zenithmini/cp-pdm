# PDM CAD Worker

在 Windows 主機上用 SolidWorks／AutoCAD 幫 PDM 轉檔、回寫 BOM 與屬性。安裝與驗證步驟見 [install.md](install.md)。

```
python -m pdm_cad_worker check   # 檢查連線、金鑰、CAD
python -m pdm_cad_worker once    # 處理一件就結束
python -m pdm_cad_worker run     # 持續執行
```

開發測試（Linux 也可以跑，用 fake 轉接器＋真的後端）：

```
pip install -r ../backend/requirements-dev.txt -e ".[test]"
python -m pytest -q tests
```
