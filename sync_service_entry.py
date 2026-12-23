#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ShuCunSyncAgent.exe 独立入口（内置 SHUCUN_SERVICE_MODE=sync）。"""
import os

os.environ["SHUCUN_SERVICE_MODE"] = "sync"

import service_wrapper  # noqa: E402

if __name__ == "__main__":
    service_wrapper.main()
