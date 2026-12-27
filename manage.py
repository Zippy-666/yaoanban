#!/usr/bin/env python
"""Django 命令行入口：runserver / migrate / test 都从这里进。"""
import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
