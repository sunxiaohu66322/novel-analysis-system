#!/bin/bash
chmod +x /home/dev/novel-rag/keep_progress.sh
echo "=== 立即跑一次保活 ==="
bash /home/dev/novel-rag/keep_progress.sh
echo ""
echo "=== 装 systemd timer（WSL 有 systemd 才行）==="
if ! pidof systemd >/dev/null 2>&1; then
  echo "WSL 没跑 systemd，改用 crontab"
  ( crontab -l 2>/dev/null | grep -v keep_progress; \
    echo "*/2 * * * * /bin/bash /home/dev/novel-rag/keep_progress.sh >> /tmp/keep_progress.log 2>&1" ) | crontab -
  crontab -l | grep keep_progress
else
  cat > /etc/systemd/system/novel-rag-progress.service <<'EOF'
[Unit]
Description=novel-rag progress bridge
After=docker.service

[Service]
Type=oneshot
ExecStart=/bin/bash /home/dev/novel-rag/keep_progress.sh
EOF
  cat > /etc/systemd/system/novel-rag-progress.timer <<'EOF'
[Unit]
Description=keep novel-rag progress bridge alive

[Timer]
OnBootSec=90
OnUnitActiveSec=120

[Install]
WantedBy=timers.target
EOF
  systemctl daemon-reload
  systemctl enable --now novel-rag-progress.timer
  systemctl status novel-rag-progress.timer --no-pager | head -8
fi
echo ""
echo "=== 最终探活 ==="
curl -s --max-time 12 http://127.0.0.1:8010/live -o /dev/null -w "http=%{http_code} time=%{time_total}s\n"
