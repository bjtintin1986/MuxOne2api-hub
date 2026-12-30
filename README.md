# SCNet2API Hub

把曙光超算互联网 `SCNet` 封装成 OpenAI 兼容接口的多 Key 网关，零第三方依赖，只需 Python 3.9+。

## 特性

- OpenAI 兼容：`/v1/models`、`/v1/chat/completions`，支持流式与非流式
- 多 Key 池：轮询 / 顺序 / 最少使用，401 / 402 / 429 / 434 自动冷却并换 Key
- 免费额度：读取控制台免费额度、按 Key 展示不同模型剩余 tokens
- 预留余量：低于预留值的 Key 自动跳过
- 平台会话：支持控制台 Cookie、`desktopToken` 自动续期、每日福利领取
- 本机看板：`http://127.0.0.1:8791/`

## 快速开始

```bash
cd scnet2api-hub
python scnet_proxy.py
```

默认监听 `127.0.0.1:8791`：

- API：`http://127.0.0.1:8791/v1`
- 看板：`http://127.0.0.1:8791/`

首次启动会自动读取 `~/.dsh/scnet-credentials.json`（如果存在），把已有的 Key 和会话导入到本项目的 `accounts/` 目录。也可以在看板「添加账号」里手动添加。

Windows 可双击 `start-scnet-proxy.bat`，停止用 `stop-scnet-proxy.bat`；Linux / macOS 使用 `start-scnet-proxy.sh` / `stop-scnet-proxy.sh`。

## Windows 安装程序

运行 `SCNet2API-Setup.exe`，默认安装到 `%LOCALAPPDATA%\Programs\SCNet2API`，并写入当前用户开机自启（无窗口静默运行）。支持静默安装：

```bash
SCNet2API-Setup.exe --silent
```

安装后访问 `http://127.0.0.1:8791/`；卸载可运行安装目录下的 `uninstall.bat`，或 `SCNet2API-Setup.exe --uninstall`。

## 客户端接入

| 客户端 | Base URL |
|---|---|
| OpenAI 兼容客户端（Cherry Studio、Chatbox、NextChat、OpenCode 等） | `http://127.0.0.1:8791/v1` |
| 任意支持 OpenAI Chat Completions 的智能体 | `http://127.0.0.1:8791/v1` |

模型名填 `/v1/models` 返回的 id，例如 `GLM-5.3-Flash`、`DeepSeek-V4.1-Flash-1017`、`SCNet-Max`。

```bash
curl http://127.0.0.1:8791/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"GLM-5.3-Flash","messages":[{"role":"user","content":"你好"}]}'
```

## 配置

数据保存在：

- `accounts/scnet-credentials.json`：Key 池、会话、轮换与预留设置
- `accounts/scnet-keys-state.json`：请求次数、冷却、免费额度快照

可通过环境变量修改端口：

```bash
SCNET2API_PORT=8791 python scnet_proxy.py
```

也可直接命令行参数：

```bash
python scnet_proxy.py --port 9000
```

## 说明

- 看板只监听本机回环地址，不暴露到局域网。
- Key 池中的 API Key 与平台 Cookie 只保存在本机 `accounts/` 目录。
- 错误 434 表示该模型免费额度已耗尽，网关会自动切换 Key 或返回上游错误。
- 这个项目独立于 `dsh-scnet-gateway`，不会修改 DSH 插件。

## 许可

本项目采用三重许可，你可以任选以下之一使用、修改和分发：

- GNU General Public License v3.0 or later（GPL-3.0-or-later）
- Apache License 2.0
- MIT License

完整许可文本见 `LICENSE`、`LICENSE-GPL-3.0`、`LICENSE-APACHE-2.0`、`LICENSE-MIT`。

SPDX-License-Identifier: `GPL-3.0-or-later OR Apache-2.0 OR MIT`
