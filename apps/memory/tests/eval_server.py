"""仅在独立的本机评测进程固定读取时间，应用不接受请求传入的系统时钟。"""

import os
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import uvicorn
from compass_memory import search
from compass_memory.main import app


def main():
    url = urlsplit(os.environ["MEMORY_DATABASE_URL"])
    if url.hostname != "127.0.0.1" or not re.fullmatch(
        r"/compass_memory_test_[a-z0-9_]+", url.path
    ):
        raise ValueError("仅支持本机独立测试库")
    search.read_clock = lambda db: datetime(2025, 12, 1, tzinfo=UTC)
    uvicorn.run(app, host="127.0.0.1", port=18435, access_log=False)


if __name__ == "__main__":
    main()
