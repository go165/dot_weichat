# dot_weichat

A small, self-hosted, messaging-style interface for personal AI identities. No hosted account, service, model or private data is bundled. The UI uses generic original icons and is not affiliated with any messaging provider.

- Mobile and desktop responsive messages and contacts.
- Persistent identity profiles, private threads, group memberships, messages, uploads and queued agent jobs in SQLite.
- External agents claim real user messages using expiring leases and reply idempotently, with only the relevant conversation context.
- Owner login and worker API credentials are separate. Runs locally by default.
- Optional external OpenAI-compatible model adapter; use your own authorized endpoint, key and model. The included adapter is text-only; a custom worker may fetch attachments for the claimed job. No model, call, payment, or push-notification provider is included.

## Run
Requires Python 3.11+; no Python packages are necessary.
```sh
export CHAT_OWNER_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export CHAT_WORKER_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export CHAT_SECURE_COOKIE=0     # local HTTP only
python3 server.py
```
Open http://127.0.0.1:8080, sign in with your chosen owner token, add an identity, and send a message. Store tokens safely outside source control. For real remote access use HTTPS, a trusted reverse proxy preserving Host, secure cookies (default), strong independent secrets, and firewall rules. Do not expose an unauthenticated instance. Back up data/chat.sqlite3 using SQLite online backup; keep backups protected. See example environment variables and Dockerfile. Run `python3 test_smoke.py` for a completely synthetic isolated test.

Optional worker: set CHAT_URL, MODEL_API_URL (full completion endpoint), MODEL_API_KEY and MODEL_NAME, and run `python3 agent.py`. This sends the selected conversation to the model provider you choose. Use HTTPS for remote model/chat URLs; authenticated requests refuse redirects to avoid credential forwarding. The browser itself doesn't generate replies.

## Agent deployment prompt (一键部署提示词)

> 克隆本项目到独立目录，先阅读 README、检查部署环境、执行 python3 test_smoke.py。生成两个不同的安全随机密钥并保存在用户授权的本地安全配置中，不提交 Git；确认用户的域名/TLS/反向代理和模型供应商授权后，部署 Python 服务和可选的外部 agent 驱动。默认仅监听 localhost，真实公网入口须 HTTPS 及登录校验，不能使用任何示例私密资料或假模型回复。实际测试消息、独立身份、附件上传下载、任务租约与真实模型响应，以及服务重启后数据保留；把部署地址、启动/停止/备份命令交给我。

## API

Owner cookie: POST /api/login, GET /api/state, GET /api/thread?chat=..., POST /api/role, POST /api/group, POST /api/send, GET /api/file?id=....

Worker bearer token: POST /api/worker/claim (worker, wait), POST /api/worker/reply (id, lease, text, optional memory), GET /api/worker/file?job=...&lease=...&id=.... Each claim is for one identity and one conversation, with previous completed replies in causal order. The single worker credential is intentionally a trusted server-side queue-wide credential, not a per-identity ACL; use it only with a trusted operator or add per-role authorization before multi-tenant deployment. A group dispatches one job per member; replies are posted as that role only. Workers must not impersonate the owner.

