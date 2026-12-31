# 部署说明

当前服务器只有公网 IP，没有域名。站点通过 HTTP 访问，Caddy 已放入编排，等有域名后再打开自动 HTTPS。

## 组成

- `deploy/docker-compose.prod.yml`：数据库、后端、前端、Caddy
- `deploy/Caddyfile`：`auto_https off`，`:80` 把首页转到 `/login`，并反代页面和 `/api`
- 密钥放在服务器受限环境文件，不进仓库

数据库、后端和前端开发端口不对公网映射。公网只应访问 80（以及以后有域名时的 443）。

## 启动

在仓库根目录：

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file /opt/data-agent/runtime.env up -d --build
```

`runtime.env` 至少需要 `POSTGRES_PASSWORD`、`DB_ROLE_SECRET` 和 `DEEPSEEK_API_KEY`。`ADMIN_PASSWORD` 至少 12 个字符，未配置时管理员登录停用。

后端启动脚本会迁移、按需灌入模拟数据，并同步数据库角色口令。

## 演示保护

`DEMO_PROTECT=true` 时：

- 每次演示登录生成独立访客账号
- 按 IP 和会话限制提问频率，并限制输入长度和并发
- 当日模型成本达到 `DEMO_DAILY_COST_LIMIT` 后，提问返回额度用尽，页面引导查看预置案例
- 北京时间每天 3 点重置模拟数据和访客会话

推进时间和批准变更仍然只给管理员。

## 国内拉镜像

若服务器访问不了 Docker Hub，需要在 Docker 的 `registry-mirrors` 里配置可用的镜像加速，再构建和拉取。访问官方 PyPI 过慢时，在环境文件里设置 `UV_DEFAULT_INDEX`，后端构建会改用该软件源。
