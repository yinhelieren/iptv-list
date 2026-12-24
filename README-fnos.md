# iptv-list 飞牛 NAS 定时发布包

用于在飞牛 NAS 上每天 `00:00` 读取本地 `iptv-clean` 生成的江苏移动 IPTV 档，生成 M3U/TXT，并推送到 GitHub。

本包只读取清单和执行 Git 推送，不会重启或修改 `iptv-clean` 容器。

## 1. 部署目录

建议放到：

```text
/vol1/tools/iptv-list
```

如果你的飞牛存储池挂载路径不是 `/vol1`，以文件管理器中实际路径为准。

## 2. 准备仓库

在 NAS 上安装 Git（或使用飞牛自带终端/套件中的 Git），然后：

```bash
mkdir -p /vol1/tools
cd /vol1/tools
git clone https://github.com/yinhelieren/iptv-list.git
```

把本包中的以下文件覆盖到仓库对应位置：

```text
scripts/update_iptv_list.py
scripts/run-fnos.sh
config/providers.json
config/providers.local.json.example
config/local.env.example
deploy/fnos-cron.txt
```

## 3. 配置真实源路径

复制本地配置：

```bash
cd /vol1/tools/iptv-list
cp config/providers.local.json.example config/providers.local.json
```

编辑 `config/providers.local.json`，把 `sourcePath` 改成飞牛上的真实路径，例如：

```json
"sourcePath": "/vol1/tools/iptv-clean/clean/profiles/江苏移动IPTV.m3u"
```

`nasBase` 仅在本地文件不存在时作为 HTTP 兜底，可填写 `http://NAS_IP:1906`。

该文件已被 `.gitignore` 忽略，不会推送到 GitHub。

## 4. 配置 GitHub 推送凭据

推荐使用 Fine-grained PAT：

1. GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens。
2. 只选择 `yinhelieren/iptv-list`。
3. Repository permissions → Contents → Read and write。
4. 生成 Token。
5. 在 NAS 上复制环境变量文件：

```bash
cp config/local.env.example config/local.env
chmod 600 config/local.env
```

写入：

```env
GITHUB_TOKEN=你的Token
GIT_BRANCH=main
```

如果 NAS 已配置 SSH Deploy Key 或 Git Credential，可以不填 Token。

## 5. 手动测试

```bash
chmod +x scripts/run-fnos.sh
./scripts/run-fnos.sh
```

查看日志：

```bash
tail -f logs/update-$(date +%F).log
```

首次运行应能看到：

- 读取本地 M3U；
- M3U/TXT 已更新或无变化；
- 有变化时自动 commit 并 push；
- 无变化时不产生空提交。

## 6. 配置飞牛每天 00:00 执行

在飞牛计划任务/任务计划中新建任务：

- 执行时间：每天 `00:00`
- 执行用户：拥有仓库和源文件读取权限的用户
- 命令：

```bash
/vol1/tools/iptv-list/scripts/run-fnos.sh
```

也可以使用系统 cron：

```cron
0 0 * * * /vol1/tools/iptv-list/scripts/run-fnos.sh
```

## 7. 注意事项

- 如果零点时 `iptv-clean` 尚未完成新一轮检测，发布的是上一轮已经生成的清单。
- 若要求“检测完成后立即发布”，需要额外监听 `status.json` 或 M3U 文件更新时间。
- `config/providers.local.json`、`config/local.env` 和 `logs/` 均不应提交到公开仓库。
- 飞牛重启后，计划任务会按系统配置继续运行；如果使用 cron，需确认 cron 服务已随系统启动。
