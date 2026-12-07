# HealthMI HRV

从小米运动健康云端读取睡眠心率变异性（HRV），生成可以离线打开的 HTML 报告。报告支持 **1 天、7 天、4 周**切换，展示夜间 HRV、7 天均值和逐日记录。取数使用 HealthMi 项目中的 Mi Fitness Python 适配器。[HealthMi](https://github.com/ShawnDiego/HealthMi)

## 安装

需要 Python 3.11 或更高版本。以下命令可以在 PowerShell 中运行。

```powershell
git clone https://github.com/zane133/HealthMI-HRV.git
cd HealthMI-HRV
python -m pip install -r requirements.txt
```

## 扫码取数

```powershell
python hrv_chart.py --qr-login --region cn --days 30
```

1. 用手机上的**米家 App** 扫描浏览器打开的小米二维码，并确认授权。使用与小米运动健康相同的小米账号。
2. 取数完成后，在项目目录双击 `hrv.html` 查看报告。打开报告时无需联网。

`--region cn` 适用于中国大陆账号。其他可选区域为 `ru`、`de`、`i2`、`sg` 和 `us`，按小米运动健康账号的实际区域选择。

## 用模拟数据预览

```powershell
python hrv_chart.py --demo --days 30
```

示例会生成 `hrv_demo.html`，可在浏览器里切换日期范围、悬停或轻触图表查看数值。指定 `--end YYYY-MM-DD` 可以选择结束日期，指定 `--output 文件名.html` 可以更改输出位置。需要静态图时，把输出文件名写成 `.png` 即可。

## 数据口径

- 睡眠记录按醒来日期归档，单位为毫秒（ms）。同一天有多个带 HRV 的睡眠记录时，采用时长最长的非小睡记录。
- 7 天均值由当天和之前 6 天的有效睡眠均值计算。缺测夜晚留空，只有中位数的记录用单独的标记展示。
- 图表阴影表示当前视图有效均值的第 25 至 75 百分位。

## 常见问题

- 遇到**登录错误 `70016`** 时，使用 `--qr-login` 重新授权。如果小米要求额外验证，先在小米页面完成验证，再重新运行命令。
- 如果**报告没有 HRV**，在手机上打开小米运动健康，确认所选日期有睡眠 HRV，且已同步至云端。然后核对 `--region` 和查询日期。
- **HTML 文件内含你的 HRV 数值**。默认输出 `hrv.html` 和 `hrv.png` 已加入 `.gitignore`，自定义输出文件也请保存在本地。
