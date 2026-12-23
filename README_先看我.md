# 物流拒收云端监控（GitHub Actions 版）

## 这是什么

不需要购买云服务器。GitHub Actions 按计划在云端运行 Python，每小时第 7、37 分钟各运行一次（约每 30 分钟一次）。任务可能延迟，不能保证准点。

## 重要：先验证快递鸟接口权限

程序按你提供的快递鸟 Python Demo 的 8001 即时查询接口结构编写。当前还没有使用你的真实 EBusinessID / ApiKey 联调，因此不能保证你的账号试用权限已包含 8001，也不能保证所有快递公司的查询参数都无需调整。第一次运行请检查 GitHub Actions 日志中的接口返回。

## 部署步骤（只需做一次）

1. 注册/登录 https://github.com 。
2. 新建一个 **Private（私有）** 仓库，例如 `logistics-refusal-monitor`。不要建 Public 仓库，避免订单信息和证据公开。
3. 将本压缩包内的全部文件上传到仓库，保持 `.github/workflows/monitor.yml` 的目录位置不变。
4. 打开仓库 `Settings → Secrets and variables → Actions → New repository secret`，逐个添加：
   - `KDNIAO_EBUSINESS_ID`：快递鸟 EBusinessID
   - `KDNIAO_API_KEY`：快递鸟 AppKey
5. 打开 `orders.csv`，将示例行替换成真实订单。每行一个单号：
   - `ShipperCode`：快递鸟公司编码，例如 SF、YTO、ZTO、STO、JD 等；必须以快递鸟支持的编码为准。
   - `LogisticCode`：快递单号。
   - `CustomerName`：顺丰等要求校验信息的快递填写收件人手机号后四位；其他快递通常留空。请勿填写完整手机号。
6. 如需邮件提醒，再添加以下 Secrets（暂不添加也可先测试轨迹和证据保存）：
   - `SMTP_HOST`：邮箱 SMTP 服务器地址
   - `SMTP_PORT`：通常 SSL 为 465
   - `SMTP_USER`：发件邮箱
   - `SMTP_PASSWORD`：邮箱授权码/应用专用密码，不是普通登录密码
   - `ALERT_TO`：接收提醒的邮箱地址
7. 打开仓库 `Actions`，启用工作流；点击 `Logistics refusal monitor → Run workflow` 可手动测试一次。
8. 查看该次运行日志。如果成功，仓库中会出现 `state.json`；发现疑似拒收时会在 `evidence/` 生成 JSON 证据文件。邮件配置正确时同时发送邮件。

## 日常使用

每天只需编辑仓库里的 `orders.csv`，提交保存即可。新增单号后会自动纳入后续轮询。程序对已经识别并提醒过的单号停止重复查询/提醒；如需重新监控同一个单号，删除 `state.json` 中对应 `alerted` 项后提交。

## 费用与限制

GitHub Free 私有仓库当前包含每月 2,000 分钟标准运行器额度；本工作流每月约运行 1,440 次，若每次运行时长较长可能超额度。建议在 GitHub `Settings → Billing` 观察 Actions 用量，并设置预算/支出限制。GitHub 官方额度说明：https://docs.github.com/en/billing/concepts/product-billing/github-actions

## 安全提醒

- 仓库必须设为 Private。
- 不要把 EBusinessID、AppKey、邮箱授权码写进 Python 文件、CSV 或聊天消息；只放在 GitHub Actions Secrets。
- `evidence/` 里会保留物流轨迹和单号，注意仓库访问权限。
- 目前保存的是 API 返回的原始 JSON 和轨迹文本，不是快递公司官方网页截图。
- 命中拒收关键词只是自动筛查结果，建议人工核对后再作为纠纷证据使用。

## 关键词

当前关键词包括：拒收、拒签、收件人拒绝签收、客户拒收、收方拒收、收件方拒收、拒绝签收、拒绝收货。可以在 `monitor.py` 的 `REJECT_WORDS` 中调整。
