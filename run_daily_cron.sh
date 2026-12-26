#!/usr/bin/env bash
set -e
cd /home/shanmukh-rao/kids_whiteboard
source venv/bin/activate
/usr/bin/flock -n /tmp/kids_studio_cron.lock /usr/bin/timeout 7200 python3 scripts/daily_batch.py >> logs/daily_batch.log 2>&1
