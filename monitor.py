#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""快递鸟 8001 物流拒收监控（GitHub Actions 定时执行）"""
import os, sys, json, csv, time, hashlib, base64, smtplib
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
REJECT_WORDS = ["拒收", "拒签", "收件人拒绝签收", "客户拒收", "收方拒收", "收件方拒收", "拒绝签收", "拒绝收货"]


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
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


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
                rows.append({"ShipperCode": code, "LogisticCode": number, "CustomerName": customer})
        return rows


def query_kdniao(order):
    eid = os.environ.get("KDNIAO_EBUSINESS_ID", "").strip()
    key = os.environ.get("KDNIAO_API_KEY", "").strip()
    if not eid or not key:
        raise RuntimeError("缺少 GitHub Secrets：KDNIAO_EBUSINESS_ID / KDNIAO_API_KEY")
    data = {"OrderCode": "", "ShipperCode": order["ShipperCode"], "LogisticCode": order["LogisticCode"]}
    if order["CustomerName"]:
        data["CustomerName"] = order["CustomerName"]
    # 快递鸟 Demo 的签名方式：MD5(RequestData JSON + ApiKey)，再 Base64。
    
    # 生成请求 JSON
    request_data = json.dumps(data)

    # 官方签名：MD5十六进制小写字符串，再进行Base64编码
    md5_hex = hashlib.md5(
        (request_data + key).encode("utf-8")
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

    # requests 会自动对表单字段进行URL编码
    print("本次查询快递公司：", data.get("ShipperCode"))
    print("是否传入CustomerName：", "CustomerName" in data)
    response = requests.post(API_URL, data=form, timeout=25)

    response.raise_for_status()
    try:
        result = response.json()
    except Exception as exc:
        raise RuntimeError(f"快递鸟返回非 JSON 内容：{response.text[:500]}") from exc
    if not isinstance(result, dict):
        raise RuntimeError(f"快递鸟返回格式异常：{str(result)[:500]}")
    return result


def extract_traces(result):
    traces = result.get("Traces") or result.get("traces") or []
    out = []
    if isinstance(traces, list):
        for item in traces:
            if isinstance(item, dict):
                t = item.get("AcceptTime") or item.get("acceptTime") or item.get("Time") or ""
                s = item.get("AcceptStation") or item.get("acceptStation") or item.get("Context") or item.get("context") or ""
                out.append((str(t), str(s)))
            else:
                out.append(("", str(item)))
    return out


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
            print(f"查询 {key}：Success={result.get('Success')} Reason={result.get('Reason', '')}")
            if result.get("Success") is False:
                print(f"接口提示失败：{result.get('Reason') or result}")
                continue
            traces = extract_traces(result)
            trace_text = "\n".join([f"{t} {s}".strip() for t, s in traces])
            matched = [line for line in trace_text.splitlines() if any(w in line for w in REJECT_WORDS)]
            if matched:
                found_at = now_cn()
                evidence = {
                    "found_at": found_at,
                    "shipper_code": order["ShipperCode"],
                    "logistic_code": order["LogisticCode"],
                    "matched_lines": matched,
                    "all_traces": traces,
                    "api_response": result,
                }
                safe_name = f"{datetime.now(TZ_CN).strftime('%Y%m%d_%H%M%S')}_{order['ShipperCode']}_{order['LogisticCode']}.json"
                (EVIDENCE / safe_name).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
                body = (f"发现疑似拒收物流！\n发现时间：{found_at}\n快递公司编码：{order['ShipperCode']}\n"
                        f"快递单号：{order['LogisticCode']}\n命中轨迹：\n" + "\n".join(matched) +
                        "\n\n完整物流轨迹和接口原始返回已保存到仓库 evidence 目录。请人工核实。")
                mailed = send_email(f"物流拒收提醒：{order['LogisticCode']}", body)
                state.setdefault("alerted", {})[key] = {"found_at": found_at, "evidence": safe_name, "email_sent": mailed}
                print(f"发现拒收并记录：{key}；邮件发送={mailed}")
            else:
                print(f"未发现拒收关键词：{key}")
        except Exception as exc:
            print(f"查询异常 {key}: {exc}")
        time.sleep(1)
    state["last_run"] = now_cn()
    save_state(state)

if __name__ == "__main__":
    main()
