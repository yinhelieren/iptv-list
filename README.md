# iptv-list

每日自动发布的 IPTV 频道清单。当前包含：

- 江苏移动：`lists/jiangsu/mobile/江苏移动IPTV.m3u`
- 江苏移动 TXT 版：`lists/jiangsu/mobile/江苏移动IPTV.txt`

后续可按相同结构增加江苏电信、安徽电信等清单。

## 订阅地址

### 江苏移动 IPTV（M3U）

主地址（GitHub Raw）：

```text
https://raw.githubusercontent.com/yinhelieren/iptv-list/main/lists/jiangsu/mobile/%E6%B1%9F%E8%8B%8F%E7%A7%BB%E5%8A%A8IPTV.m3u
```

备用地址（Fastly jsDelivr）：

```text
https://fastly.jsdelivr.net/gh/yinhelieren/iptv-list@main/lists/jiangsu/mobile/%E6%B1%9F%E8%8B%8F%E7%A7%BB%E5%8A%A8IPTV.m3u
```

### 江苏移动 IPTV（TXT）

主地址（GitHub Raw）：

```text
https://raw.githubusercontent.com/yinhelieren/iptv-list/main/lists/jiangsu/mobile/%E6%B1%9F%E8%8B%8F%E7%A7%BB%E5%8A%A8IPTV.txt
```

备用地址（Fastly jsDelivr）：

```text
https://fastly.jsdelivr.net/gh/yinhelieren/iptv-list@main/lists/jiangsu/mobile/%E6%B1%9F%E8%8B%8F%E7%A7%BB%E5%8A%A8IPTV.txt
```

影视仓等播放器优先使用 M3U；如果 GitHub Raw 加载失败，可切换到 jsDelivr 备用地址。

## 数据来源

清单由内网 `iptv-clean` 服务生成：

- 优先读取 NAS 共享文件：`\\NAS_IP\tools\iptv-clean\clean\profiles\江苏移动IPTV.m3u`
- HTTP 兜底地址：`http://NAS_IP:1906/profiles/江苏移动IPTV.m3u`

M3U 保留原始分组、EPG、回看等属性；TXT 按常见的 `分组,#genre#` 格式从 M3U 转换，频道名末尾的画质和备源标记会被清理。

真实 NAS 地址和共享路径只写在 `config/providers.local.json`。该文件已加入 `.gitignore`，不会提交；脚本会按 `key` 用本地配置覆盖 `config/providers.json` 中的占位值。

## 目录约定

```text
lists/
  jiangsu/
    mobile/
      江苏移动IPTV.m3u
      江苏移动IPTV.txt
    telecom/
      江苏电信IPTV.m3u
      江苏电信IPTV.txt
  anhui/
    telecom/
      安徽电信IPTV.m3u
      安徽电信IPTV.txt
```

## 新增运营商或地区

在 `config/providers.json` 中增加公开模板；如果需要填写真实内网地址，复制为 `config/providers.local.json` 并在其中填写：

```json
{
  "key": "jiangsu-telecom",
  "enabled": true,
  "nasBase": "http://NAS_IP:1906",
  "sourcePath": "\\\\NAS_IP\\tools\\iptv-clean\\clean\\profiles\\江苏电信IPTV.m3u",
  "profileName": "江苏电信IPTV",
  "province": "jiangsu",
  "operator": "telecom",
  "outputDir": "lists/jiangsu/telecom",
  "m3uFileName": "江苏电信IPTV.m3u",
  "txtFileName": "江苏电信IPTV.txt",
  "displayName": "江苏电信 IPTV"
}
```

然后运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Update-IptvList.ps1
```

脚本只在 M3U/TXT 内容发生变化时提交并推送；没有变化时不会产生空提交。

## 每日 00:00 自动执行

Windows 计划任务名称：`iptv-list-daily`。任务每天 00:00 运行更新脚本，执行日志位于 `logs/`。

如果电脑在 00:00 处于关机或休眠状态，任务会在恢复可用后补跑。
