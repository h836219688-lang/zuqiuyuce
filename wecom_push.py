# -*- coding: utf-8 -*-
"""
企业微信群机器人推送: 把分析结果推到企业微信群。

企业微信机器人 webhook: https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=KEY
支持 markdown / text / news, 无需加签(可选 IP 白名单)。

用法:
    from wecom_push import send_markdown
    send_markdown(WEBHOOK, "### 标题\n正文")
"""
import json
import urllib.request


def send_markdown(webhook, content):
    """发送 markdown 消息到企业微信群"""
    payload = {"msgtype": "markdown", "markdown": {"content": content}}
    return _post(webhook, payload)


def send_text(webhook, content, mentioned_list=None):
    """发送文本消息(可 @人)"""
    payload = {"msgtype": "text", "text": {"content": content}}
    if mentioned_list:
        payload["text"]["mentioned_list"] = mentioned_list
    return _post(webhook, payload)


def _post(webhook, payload):
    req = urllib.request.Request(
        webhook, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


def fmt_matches(matches):
    """把分析结果列表格式化为 markdown"""
    lines = []
    for m in matches:
        lines.append(f"**{m['home']} vs {m['away']}**（{m.get('league','')}）")
        if m.get("odds"):
            lines.append(f"> 赔率: {m['odds']}")
        if m.get("signals"):
            for s in m["signals"]:
                lines.append(f"> 盘口: {s}")
        if m.get("ai"):
            lines.append(f"> AI: {m['ai']}")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    import os
    webhook = os.environ.get("WECOM_WEBHOOK", "")
    if not webhook:
        print("未配置 WECOM_WEBHOOK, 跳过测试")
    else:
        r = send_markdown(webhook, "### 企业微信推送测试 ✅\n\n推送通道已打通")
        print("发送结果:", r)
