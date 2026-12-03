#!/usr/bin/env bash
set -euo pipefail

DOMAIN="harjutamine.taavitoomsalu.com"
SITE="/etc/nginx/sites-available/music-practice-planner"
ENABLED="/etc/nginx/sites-enabled/music-practice-planner"
BOOTSTRAP="$(dirname "$0")/harjutamine-bootstrap.nginx.conf"
FINAL="$(dirname "$0")/harjutamine.nginx.conf"

if sudo test -e "$SITE"; then
  if ! sudo grep -q 'music-practice-planner-managed' "$SITE"; then
    printf 'Refusing to overwrite an unrelated Nginx site: %s\n' "$SITE" >&2
    exit 1
  fi
else
  sudo install -o root -g root -m 0644 "$BOOTSTRAP" "$SITE"
fi
if sudo test -L "$ENABLED"; then
  if [ "$(sudo readlink "$ENABLED")" != "$SITE" ]; then
    printf 'Refusing to replace an unrelated Nginx link: %s\n' "$ENABLED" >&2
    exit 1
  fi
else
  sudo ln -s "$SITE" "$ENABLED"
fi

sudo nginx -t
sudo systemctl reload nginx

# Certbot prompts for the contact address and terms acceptance.
sudo certbot --nginx --redirect -d "$DOMAIN"

sudo install -o root -g root -m 0644 "$FINAL" "$SITE"
sudo nginx -t
sudo systemctl reload nginx
