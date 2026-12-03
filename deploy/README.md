# Deployment notes

The app runs as a non-root container user matching the server's `taavi` UID (1001).
It binds only to `127.0.0.1:8002`; Nginx is the public TLS endpoint. The app keeps
accounts in `data/accounts.sqlite3` and lesson/practice records in the same persistent
`data/` volume. Do not copy the development `data/` directory to the server by default.

Before starting the container, the server project directory needs a private `.env`
containing `OPENAI_API_KEY` and a random `SECRET_KEY` of at least 32 characters. Compose
sets `APP_ENV=production`, which requires the key and enables secure session cookies.
To receive new teacher application notifications, also configure `MAIL_HOST`, `MAIL_PORT`,
`MAIL_SECURITY` (`starttls`, `ssl`, or `none`), optional `MAIL_USERNAME` and `MAIL_PASSWORD`,
`MAIL_FROM`, and `ADMIN_NOTIFICATION_EMAIL`. If these are missing or mail delivery fails,
the application request is still saved and visible in **Õpetajate taotlused**.
Build the image, create the initial teacher account, then start the container:

```bash
docker-compose build
docker-compose run --rm planner python manage_accounts.py create-teacher
docker-compose up -d
```

`create-teacher` can be run again for a manually provisioned beta teacher. A teacher
can also request an account from the login page; the app owner approves the request
before it can access student or AI features. Self-service password recovery is not
available yet.

The initial Nginx config returns 404 over HTTP so credentials are never served without
TLS. After the container is running, run `deploy/enable-site.sh` from the project root.
It adds a separate 404-only bootstrap vhost, asks Certbot for a certificate, then
installs the HTTPS proxy config. The final config redirects HTTP to HTTPS and proxies
only to the loopback-bound app.

Point your domain's A record to your server's public IPv4 address. Keep the app container
and Nginx site separate from the server's existing services.

Install a daily private backup of the account database and lesson/practice JSON files:

```bash
bash deploy/install-backup-cron.sh
```

The script writes mode-0600 archives under `~/backups/music-practice-planner`, keeps
30 days, and schedules the job for 03:23. These backups stay on the same VPS, so they
help recover accidental edits/deletions but do not protect against loss of the server.
Choose an encrypted off-site destination before expanding the public user base.
