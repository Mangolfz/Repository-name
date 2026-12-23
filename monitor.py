
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""快递鸟 8001 物流拒收监控（GitHub Actions 定时执行）"""

import os
import json
import csv
import time
import hashlib
import base64
import smtplib
from pathlib import Path
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage

import requests

ROOT = Path(__file__).resolve().parent
ORDERS = ROOT / "orders.csv"
STATE = ROOT / "state.json"
EVIDENCE = ROOT / "evidence"

API_URL = "https://api.kdniao.com/Ebusiness/EbusinessOrderHandle.aspx"
TZ_CN = timezone(timedelta(hours=8))

# 拒收相关关键词
REJECT_WORDS = [
    "拒收", "拒签", "收件人拒绝签收",
    "客户拒收", "收方拒收", "收件方拒收",
    "拒绝签收", "拒绝收货", "已被拒收",
]

# 快递鸟 8001 拒收状态码
REJECT_CODES = {"404"}


def now_cn():
    return datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")


def load_state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"alerted": {}, "last_run": None}


def save_state(state):
    STATE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


def read_orders():
    if not ORDERS.exists():
        raise RuntimeError("找不到 orders.csv")

    with ORDERS.open("r", encoding="utf-8-sig", newline="") as f:
        rows = []
        for row in csv.DictReader(f):
            code = (row.get("ShipperCode") or "").strip().upper()
            number = (row.get("LogisticCode") or "").strip()
            customer = (row.get("CustomerName") or "").strip()

            if code and number:
                rows.append({
                    "ShipperCode": code,
                    "LogisticCode": number,
                    "CustomerName": customer
                })
        return rows


def query_kdniao(order):
    eid = os.environ.get("KDNIAO_EBUSINESS_ID", "").strip()
    api_key = os.environ.get("KDNIAO_API_KEY", "").strip()

    if not eid or not api_key:
        raise RuntimeError(
            "缺少 GitHub Secrets：KDNIAO_EBUSINESS_ID / KDNIAO_API_KEY"
        )

    data = {
        "OrderCode": "",
        "ShipperCode": order["ShipperCode"],
        "LogisticCode": order["LogisticCode"]
    }

    if order["CustomerName"]:
        data["CustomerName"] = order["CustomerName"]

    request_data = json.dumps(data)

    md5_hex = hashlib.md5(
        (request_data + api_key).encode("utf-8")
    ).hexdigest()

    sign = base64.b64encode(
        md5_hex.encode("utf-8")
    ).decode("ascii")

    form = {
        "RequestType": "8001",
        "EBusinessID": eid,
        "RequestData": request_data,
        "DataSign": sign,
        "DataType": "2",
    }

    print("本次查询快递公司：", data.get("ShipperCode"))
    print("是否传入CustomerName：", "CustomerName" in data)

    response = requests.post(API_URL, data=form, timeout=25)
    response.raise_for_status()

    try:
        result = response.json()
    except Exception as exc:
        raise RuntimeError(
            f"快递鸟返回非 JSON 内容：{response.text[:500]}"
        ) from exc

    if not isinstance(result, dict):
        raise RuntimeError(
            f"快递鸟返回格式异常：{str(result)[:500]}"
        )

    return result


def get_trace_items(result):
    """兼容 Traces 为列表、单个字典或嵌套 Trace 的情况。"""

    traces = result.get("Traces") or result.get("traces") or []

    if isinstance(traces, list):
        return [x for x in traces if isinstance(x, dict)]

    if isinstance(traces, dict):
        nested = (
            traces.get("Trace")
            or traces.get("Traces")
            or traces.get("Items")
            or traces.get("items")
        )

        if isinstance(nested, list):
            return [x for x in nested if isinstance(x, dict)]

        if isinstance(nested, dict):
            return [nested]

        return [traces]

    return []


def extract_traces(result):
    """提取轨迹，保留 Action、Remark 等字段。"""

    items = get_trace_items(result)
    output = []

    for item in items:
        output.append({
            "AcceptTime": item.get("AcceptTime") or item.get("acceptTime") or item.get("Time") or "",
            "AcceptStation": item.get("AcceptStation") or item.get("acceptStation") or item.get("Context") or item.get("context") or "",
            "Action": item.get("Action") or item.get("action") or "",
            "Location": item.get("Location") or item.get("location") or "",
            "Remark": item.get("Remark") or item.get("remark") or "",
            "Original": item
        })

    return output


def detect_rejection(result, traces):
    """同时检查拒收文字、StateEx 和每条轨迹的 Action。"""

    matched = []

    # 1. 检查顶层 StateEx
    state_ex = str(result.get("StateEx") or "").strip()

    if state_ex in REJECT_CODES:
        matched.append(f"快递鸟状态码 StateEx={state_ex}（拒收/退件）")

    # 2. 检查每条轨迹的 Action 和全部文字字段
    action_codes = []

    for item in traces:
        action = str(item.get("Action") or "").strip()
        if action:
            action_codes.append(action)

        if action in REJECT_CODES:
            matched.append(
                f"{item.get('AcceptTime', '')} "
                f"轨迹状态 Action={action}（拒收/退件）"
            )

        original = item.get("Original") or {}

        # 将轨迹中的所有字段拼接，避免漏掉 Remark 等字段
        text_parts = []
        for value in original.values():
            if isinstance(value, (str, int, float)):
                text_parts.append(str(value))

        text_content = " ".join(text_parts)

        for word in REJECT_WORDS:
            if word in text_content:
                line = (
                    f"{item.get('AcceptTime', '')} "
                    f"{item.get('AcceptStation', '')} "
                    f"{item.get('Remark', '')}"
                ).strip()

                if not line:
                    line = text_content

                if line not in matched:
                    matched.append(line)

                break

    return matched, state_ex, action_codes


def send_email(subject, body):
    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "").strip()
    to_addr = os.environ.get("ALERT_TO", "").strip()

    if not all([host, user, password, to_addr]):
        print("邮件未配置：本次只保存证据，不发送邮件。")
        return False

    port = int(os.environ.get("SMTP_PORT", "465"))

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.set_content(body)

    with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
        smtp.login(user, password)
        smtp.send_message(msg)

    return True


def main():
    EVIDENCE.mkdir(exist_ok=True)

    state = load_state()
    orders = read_orders()

    print(f"[{now_cn()}] 本轮读取到 {len(orders)} 个有效单号")

    if not orders:
        print("orders.csv 暂无有效单号，结束。")
        return

    for order in orders:
        key = f"{order['ShipperCode']}:{order['LogisticCode']}"

        if key in state.get("alerted", {}):
            print(f"已发现并提醒过，跳过：{key}")
            continue

        try:
            result = query_kdniao(order)

            print(
                f"查询 {key}："
                f"Success={result.get('Success')} "
                f"Reason={result.get('Reason', '')}"
            )

            if result.get("Success") is False:
                print(f"接口提示失败：{result.get('Reason') or result}")
                continue

            traces = extract_traces(result)

            matched, state_ex, action_codes = detect_rejection(
                result, traces
            )

            print(f"快递鸟 StateEx：{state_ex or '未返回'}")
            print(f"读取到轨迹数量：{len(traces)}")
            print(f"轨迹 Action 状态码：{action_codes or '未返回'}")

            if matched:
                found_at = now_cn()

                evidence = {
                    "found_at": found_at,
                    "shipper_code": order["ShipperCode"],
                    "logistic_code": order["LogisticCode"],
                    "state": result.get("State"),
                    "state_ex": state_ex,
                    "matched_lines": matched,
                    "all_traces": traces,
                    "api_response": result,
                }

                safe_name = (
                    f"{datetime.now(TZ_CN).strftime('%Y%m%d_%H%M%S')}_"
                    f"{order['ShipperCode']}_"
                    f"{order['LogisticCode']}.json"
                )

                evidence_path = EVIDENCE / safe_name

                evidence_path.write_text(
                    json.dumps(evidence, ensure_ascii=False, indent=2),
                    encoding="utf-8"
                )

                body = (
                    f"发现疑似拒收物流！\n"
                    f"发现时间：{found_at}\n"
                    f"快递公司编码：{order['ShipperCode']}\n"
                    f"快递单号：{order['LogisticCode']}\n"
                    f"StateEx：{state_ex}\n"
                    f"命中轨迹：\n"
                    + "\n".join(matched)
                    + "\n\n完整物流轨迹和接口原始返回已保存到仓库 evidence 目录。"
                    "\n请人工核实。"
                )

                mailed = send_email(
                    f"物流拒收提醒：{order['LogisticCode']}",
                    body
                )

                state.setdefault("alerted", {})[key] = {
                    "found_at": found_at,
                    "evidence": safe_name,
                    "email_sent": mailed
                }

                # 立即保存状态，防止后续运行重复提醒
                save_state(state)

                print(
                    f"发现拒收并记录：{key}；"
                    f"邮件发送={mailed}；"
                    f"证据文件={safe_name}"
                )

            else:
                print(
                    f"未发现拒收：{key}；"
                    f"本次轨迹数量={len(traces)}"
                )

        except Exception as exc:
            print(f"查询异常 {key}: {exc}")

        time.sleep(1)

    state["last_run"] = now_cn()
    save_state(state)


if __name__ == "__main__":
    main()
