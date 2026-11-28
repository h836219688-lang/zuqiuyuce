# -*- coding: utf-8 -*-
"""
钉钉群机器人推送: 把分析结果推到钉钉群。

支持两种安全设置:
  1. 加签(推荐): webhook + secret(SEC开头密钥), HMAC-SHA256 签名
  2. 关键词: 消息必须包含关键词

用法:
    from dingtalk_push import send_markdown
    send_markdown(WEBHOOK, "标题", "正文内容", secret=SECRET)
"""
import base64
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request


def _sign(secret):
    """钉钉加签: timestamp + secret -> sign"""
    ts = str(round(time.time() * 1000))
    string_to_sign = f"{ts}\n{secret}"
    hmac_code = hmac.new(secret.encode("utf-8"),
                         string_to_sign.encode("utf-8"),
                         digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    return ts, sign


def send_markdown(webhook, title, text, secret=None):
    """发送 markdown 消息到钉钉群, 返回响应"""
    url = webhook
    if secret:
        ts, sign = _sign(secret)
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={ts}&sign={sign}"
    payload = {
        "msgtype": "markdown",
        "markdown": {"title": title, "text": text},
    }
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


def send_text(webhook, text, secret=None):
    payload = {"msgtype": "text", "text": {"content": text}}
    url = webhook
    if secret:
        ts, sign = _sign(secret)
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={ts}&sign={sign}"
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


if __name__ == "__main__":
    print("测试模式: 请先配置 DINGTALK_WEBHOOK 和 DINGTALK_SECRET 环境变量")
    import os
    webhook = os.environ.get("DINGTALK_WEBHOOK", "")
    secret = os.environ.get("DINGTALK_SECRET", "")
    if not webhook:
        print("未配置 webhook, 跳过测试")
    else:
        r = send_markdown(webhook, "测试", "### 钉钉推送测试 ✅\n\n推送通道已打通", secret)
        print("发送结果:", r)
