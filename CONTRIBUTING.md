# 贡献指南

使用 Python 3.12+，在仓库根目录创建虚拟环境并安装开发依赖。

```sh
python -m pip install -r requirements.txt
python -m compileall -q backend scripts
```

一次 PR 处理一个问题。提交可复现的合成样本，说明原行为、改动与验证环境。修改数据结构时附上升级和回退验证。请用新建演示库或脱敏样本复现并记录测试结果。提交前核对暂存文件，禁止上传真实日志、用户文件、数据库和本机路径。安全问题按 [SECURITY.md](SECURITY.md) 私下反馈。
