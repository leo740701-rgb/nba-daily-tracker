import os
import requests

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
REPORT_PATH = "data/nba_analysis.md"
MAX_LEN = 1900  # Discord 單則上限為 2000 字，預留緩衝避免失敗


def split_message(text, max_len=MAX_LEN):
    chunks = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > max_len:
            if current.strip():
                chunks.append(current)
            current = line
        else:
            current += line
    if current.strip():
        chunks.append(current)
    return chunks


def main():
    if not WEBHOOK_URL:
        print("未設定 DISCORD_WEBHOOK_URL，略過 Discord 推播。")
        return

    if not os.path.exists(REPORT_PATH):
        print(f"找不到報告檔案：{REPORT_PATH}")
        return

    with open(REPORT_PATH, "r", encoding="utf-8") as f:
        content = f.read().strip()

    if not content:
        print("報告內容為空，略過推播。")
        return

    chunks = split_message(content)
    for i, chunk in enumerate(chunks, 1):
        resp = requests.post(
            WEBHOOK_URL,
            json={"content": chunk},
            timeout=15,
        )
        resp.raise_for_status()
        print(f"已送出第 {i}/{len(chunks)} 則 Discord 訊息。")


if __name__ == "__main__":
    main()
