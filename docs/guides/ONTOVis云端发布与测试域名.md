# ONTOVis 云端发布与测试域名

## 环境入口

| 环境 | ONTOVis | OntoBase 权威源 | 当前运行位置 |
| --- | --- | --- | --- |
| 测试 | `https://testvis.ontobase.ai` | `https://test.ontobase.ai` | 153，公网走已有 Cloudflare Tunnel，办公网直达 153 的 HTTPS |
| 生产 | `https://vis.ontobase.ai` | `https://demo.ontobase.ai` | OntoBase 已在云端。ONTOVis 已准备前端包和私有存储，生产后台待部署 |

2026-12-02 切换了测试入口。当前 `vis` 首页临时跳转到新测试站，旧域名的 API 返回 410。测试站登录后在当前域名建立会话。旧书签中以 `#` 开头的项目路由可随首页跳转保留。

## 153 测试环境

Cloudflare 的 `testvis` 记录为代理 CNAME，目标是现有 153 Tunnel。独立的 `testvis` ingress 转到回环端口 18082，保留其他应用规则。OpenWrt 向办公网返回 192.168.2.153。Nginx 以独立证书提供该主机的 HTTPS，Certbot 续期后先检查配置再重载。会话服务显式使用 `--origin https://testvis.ontobase.ai`。测试侧的私有照片传输继续使用原有服务。[Nginx 配置](../../deploy/nginx-workbench.conf) · [测试站运行维护](153项目登记PG运行维护.md)

以下命令分别核对公网和办公网。对照发布清单检查两条路径返回的 `frontendRelease`、`backendRelease` 和 `sourceRelease`。单独发布前端时，`backendRelease` 应对应继续运行的后台版本。匿名读取项目数据应返回 401，跨源写请求应返回 403。登录后的资料验收使用当前项目的实际授权账号。

```sh
curl -fsS https://testvis.ontobase.ai/health
curl --noproxy '*' --resolve testvis.ontobase.ai:443:192.168.2.153 -fsS https://testvis.ontobase.ai/health
```

## 生产候选包

在干净的 ONTOVis 提交上使用 Node 22、已安装的工作台依赖和已验收的登录视频及海报。`release_dir` 指向本轮输出目录，`login_media` 指向这两份素材所在的目录。下面的命令只在本地构建。

```sh
export VITE_ONTOBASE_WEB_ORIGIN=https://demo.ontobase.ai
export VITE_ONTOVIS_PHOTO_TRANSPORT=same-origin
python3 -m tools.build_workbench --check \
  --media-dir "$login_media" --public-dir "$release_dir/_work/build-media"
python3 -m tools.prepare_cloudflare_release \
  --revision "$(git rev-parse HEAD)" \
  --dist output/compact-workbench-20261021/workbench-dist \
  --destination "$release_dir/edge-candidate"
wrangler deploy --dry-run --config "$release_dir/edge-candidate/wrangler.json" \
  --outdir "$release_dir/_work/worker-bundle"
```

包中 `public/` 只包含工作台静态资源。打包会检查入口脚本、登录素材摘要和生产域名，拒绝测试站及测试照片服务地址。前端和媒体文件摘要位于包外层的 `package-sha256.json`。照片经同源 API 并沿用用户及项目权限。Worker 将会话及工作台 API 转发给私有服务绑定 `WORKBENCH`，健康检查同时读取前后台版本。初始配置关闭公网预览和域名绑定。[打包程序](../../tools/prepare_cloudflare_release.py) · [Worker](../../deploy/cloudflare/worker.mjs) · [部署配置](../../deploy/cloudflare/wrangler.json)

## 项目资产

R2 桶 `ontovis-prod` 位于 APAC。2026-12-02 创建后核对为 0 个对象，公共开发 URL 已关闭，也没有自定义域名。项目模型、缩略图、地形与影像通过项目归属和已保存场景修订生成清单。该清单不含源端照片、文档原件、业务数据库或部署历史。照片、文档等固定引用在恢复后仍须通过生产 OntoBase API 核权回读。[清点与导出程序](../../tools/cloud_project_assets.py) · [Cloudflare R2 访问设置](https://developers.cloudflare.com/r2/buckets/public-buckets/)

在能够只读访问项目库的机器上运行。目标目录须位于源库之外。`--export-tar` 写入新文件并逐项核对包内 SHA-256，清单或打包失败时退出。省略此参数可单独盘点。

```sh
umask 077
python3 -m tools.cloud_project_assets \
  --library "$project_library" --connection ontobase-primary --project Demo-PDS \
  --export-tar "$release_dir/Demo-PDS-assets.tar" > "$release_dir/project-assets.json"
```

本次匹配 237 个文件，共 232,651,122 字节，其中有 84 个模型文件、42 个缩略图、91 个地形文件、20 个影像文件。地形和影像分别覆盖 13 和 10 个固定版本。私有包保存在 153，文件归属、第三方分发权和生产项目的授权范围核对后，再按清单向该桶导入并回读校验。

## 正式切换前

1. **持久化业务数据。** 当前项目登记与分析修订使用 ONTOVis 自有 PostgreSQL，场景、工单和其他业务数据仍使用 SQLite 及本地文件。登记还关联运行目录及其文件系统身份。为生产准备独立的 ONTOVis 数据库和角色，将需要跨实例保留的事务状态迁至持久数据库，固定二进制放私有 R2。Cloudflare 容器的可写层随实例停止而丢失。在重建实例后实际回读一次已确认成功的写入，是生产候选的验收条件。[现行数据布局](153项目登记PG运行维护.md) · [Cloudflare 容器生命周期](https://developers.cloudflare.com/containers/concepts/architecture/)
2. **部署私有后台。** 使用绑定名对应的服务 `ontovis-prod-workbench`。后台以 `https://vis.ontobase.ai` 为允许的浏览器源，以 `https://demo.ontobase.ai` 为唯一生产业务来源。安装证书信任链，复用当前用户登录和逐项目权限检查。只向该服务提供 ONTOVis 自己的凭据。API 读写权限、资料查询和撤权均由实际源端判定。[权威源连接](../../apps/api/authority.py) · [服务绑定](https://developers.cloudflare.com/workers/runtime-apis/bindings/service-bindings/)
3. **验收独立候选。** 在权限受控的候选入口验证生产项目登录、跨项目拒绝、现存场景、画布及固定引用、实际照片和手册原页、模型加载、视频分段、工单及画布保存后重开。停止并重建后台，再比较修订、附件摘要、已确认写入及权限。冷启动、恢复和撤权记录应对应同一组程序与数据版本。测试站继续独立提供服务。
4. **授权后切换域名。** 保存当时的 DNS、Tunnel 与 Worker 版本，绑定 `vis.ontobase.ai` 到已验收的生产 Worker。复验公网和办公网的登录、读写、健康及域名隔离。切换后如需回退，恢复上一份相容的生产版本及其数据快照。首次上线尚无已验收的生产版本时，使用维护响应，并保留生产写入供核对。

测试站本轮变更的回退点包含 153 的原 Nginx 配置、Tunnel 配置、服务启动参数及单条 DNS 记录。在测试域名变更需要撤回时，先核对其他站点在期间的新增规则，逐项回退，并用 `nginx -t`、`cloudflared tunnel ingress validate` 和公网、办公网检查复验。原 A 记录曾从公网返回 522，回退时也需检查目标源站是否可达。
