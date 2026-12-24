# 0046 · 亚马逊写操作与只读工具分开

2026-12-21 · 本地验证

## 决定

仅在工作台专用的 `POST /v1/amazon/operations` 接受登记过的操作。没有服务令牌时拒绝请求。写入需要与请求正文绑定的短时签名和未用过的工单。签名由受信任的工作台服务生成，人工权限由工作台校验。保护服务令牌与服务器同等重要。不要将这个入口透传给模型或暴露到公网。

刊登新建使用 PUT，编辑只允许 PATCH 文案、图片、报价或库存。先用 `VALIDATION_PREVIEW` 核对，正式发送前复查原值。平台写入不做网络重试。广告只使用已配置站点的卖家档案。每张起步工单建立一个暂停的 SP 活动，逐步记录活动、广告组、商品广告和关键词 ID。批量回执按行校验，部分成功时保留已确认对象。禁止用商业写入作连接测试。

## 可复现的契约

[selling-partner-api-models](https://github.com/amzn/selling-partner-api-models) 中的 Listings Items 和 Product Type Definitions、[Sponsored Products OpenAPI](https://d1y2lf8k3vrkfu.cloudfront.net/openapi/en-us/dest/SponsoredProducts_prod_3p.json) 的链接列在 `scripts/amazon_contracts.py`。把三个 JSON 模型按列出的顺序下载到本地，用 `python scripts/amazon_contracts.py listings.json definitions.json ads.json` 更新测试夹具，再运行 `python -m pytest tests/test_amazon_operations.py`。测试检查路径、参数、必填、枚举、请求头和多状态回执。具体商品类型字段和实际权限仍需目标卖家的在线预校验。

## 电脑通道

本机表单剧本仅接收业务字段。页面上的店铺、站点和原对象必须能唯一核对。网页上的下拉项需提前选好。上传只允许经过重新编码的任务图片和当前浏览器拥有的系统选图框。未读回文件名、按钮不唯一、验证码、锁屏或等待确认时字段改变都会停止。点击成功仍须在平台核对。
