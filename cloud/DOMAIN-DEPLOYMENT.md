# hyperlist.top 域名接入记录

日期：2026-11-29。目标：京东云 117.72.149.73。

## 已完成

- 在用户现有阿里云账号核实新购域名 hyperlist.top 已实名认证。
- 新增 @ 和 www 两条 A 记录，均为 117.72.149.73、TTL 10 分钟；未改 replog.top。阿里云读回及公共 DNS 查询通过。
- 原服务 superlist-api、superlist-maintenance、nginx 正常。新站点独立配置于 /etc/nginx/sites-available/hyperlist；旧默认站点未覆盖。
- 官网、隐私政策、用户协议部署到 /var/www/superlist-site；内容来自 cloud 分支 site/。未上传任何本机测试账号数据库。
- Let's Encrypt 证书通过 DNS TXT 验证签发，覆盖 hyperlist.top 和 www.hyperlist.top，有效至 2027-02-27。www 跳转主域名。
- /v1/、/health 和权益公钥接口反代到现有服务，/internal/、/docs、/redoc、/openapi.json 保持隐藏。
- 服务端 CLOUD_PUBLIC_URL 改为 https://hyperlist.top，原配置备份为 /etc/superlist/cloud.env.before-hyperlist-20261129（0600）。API 已重启并确认 active。
- 服务器本机通过 HTTPS 校验证书，首页、/privacy、/terms、/health、/v1/auth/methods 均为 200；/internal/credits/debit 为 404。
- 电脑版默认协议链接改为新域名；19 项 cloudaccount 测试通过。未把用户运行中的电脑版强制切换账号服务地址。

## 未完成及准确边界

1. 外网访问尚未通过：本机访问服务器 IP 的 /health 为 200，而新域名 HTTPS 握手超时。HTTP 证书验证部分节点返回 403，另有节点到达 nginx 并返回 200。需要核对京东云域名备案/接入限制及外部线路，不能仅凭服务器本机 200 宣称公网正常。
2. 实名认证不等于 ICP 备案；本次只核实实名认证，未证明新域名已备案。
3. 证书本次为浏览器手动添加 TXT。自动 DNS 续期尚未接通；现有 certbot 定时器不等于可自动续期。处理办法：外网 HTTP 验证恢复后改为 webroot 并做续期演练，或配置最小权限 DNS API。服务器 /root/hyperlist-cert/README.txt 留有操作说明；默认验证钩子快速失败，不会伪称续期成功。成功续期后的 nginx 重载钩子已放置。验证 TXT 为本次公共验证值，不是密钥。
4. 正式服务器 /v1/auth/methods 仍未提供邮箱登录；其平台登录配置也均为 false。已有邮箱验证码代码仍需发布和配置 SMTP、真账号收码验证。未用 Miles/8888 作为生产账号。

## 恢复方式

- 只撤下 /etc/nginx/sites-enabled/hyperlist，nginx -t 通过后重载，即退回原默认站点；保留原站点和证书备份。
- 如需回退服务端地址，把上述 cloud.env 备份恢复为 /etc/superlist/cloud.env，保留 0600，然后重启 superlist-api。
- DNS 回退只操作这次新增的 hyperlist.top @、www A 记录与 _acme-challenge TXT，勿改其它域名。

## 独立设计稿

事项导航和按钮演示未接入生产页面。保存在 docs/ui-preview/事项导航与按钮演示.html（纯虚构数据），本机演示地址 http://127.0.0.1:47891/。完成、取消、撤销和开始执行可模拟；已检查 320、390、900、1280 宽度无横向溢出。
