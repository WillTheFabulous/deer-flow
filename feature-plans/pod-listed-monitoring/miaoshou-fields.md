# 妙手开放平台：上架之后能记录的数据（梳理）

[Last Updated: 2026-11-09]

来源：仓库根目录 `妙手开放平台API文档.pdf`（1297 页），以及 2026-11-07 对四家店的只读实测。实测结果和文档对不上的地方，以实测为准，标「实测」。

## 一句话结论

- 上架那一侧（发布记录、店铺授权）现在就有完整数据：上架时间精确到秒，还带 Temu 商品 ID、卖家中心链接、类目和失败原因。
- 订单那一侧：11-07 12:17–12:28 四家店在妙手重新授权订单 Token 之后，订单开始同步进妙手。动销、销量、尺码、售后都能按订单算，但金额只有申报价。
- 曝光、点击、转化、评价、在售 / 下架状态，妙手都拿不到，只能等 Temu 官方接口，或者人工填。

## PDF 里有什么（按组）

| 组 | 页 | 和上架后监控的关系 |
| --- | --- | --- |
| 店铺、公共采集箱 | 8–50 | 店铺列表用得上（授权到期） |
| TikTok / Temu 全托 / Ozon / Shopee / 美客多采集箱 | 51–303、488–762 | 不是我们的平台，不用 |
| **Temu 半托采集箱（`pddkj_choice`）** | 304–487 | **发布记录列表**、采集箱列表 |
| AI 图片 / 翻译 / 图片空间 | 765–803 | 不用 |
| 物流渠道 | 804–994 | 不用 |
| **订单 / 包裹 / 售后** | 995–1068 | **订单包裹列表、退货退款列表**；物流轨迹以后再说 |
| 采购、供应商 | 1069–1163 | POD 不用 |
| ERP 商品 / SKU / 库存 / 统计 | 1164–1289 | 要先在妙手 ERP 建商品并配对；本账号商品数为 0，不用 |

## A. 发布记录（现在就有数据）

接口 `/open/v1/product/collect_box/pddkj_choice/move_collect/search_move_collect_list`，一条 = 一次发布到一家店。

- **实测**：成功 2991 条、失败 18 条，最早一条是 2026-07-23，处理中 / 已取消都是 0。每页最多 20 条，新的在前。
- 能按状态（success / fail / processing / cancel）和平台商品 ID 筛。

| 字段 | 含义 | 记来干什么 |
| --- | --- | --- |
| `itemNum` | 货号（FLow0324） | 对到底账那一款 |
| `shopId` / `shopName` | 店铺 | 认是哪家店（同一个妙手店铺在两个租户各一行时按前缀整段认） |
| `platformItemId` | Temu 卖家中心 productId（如 48572903048） | 「Temu 商品 ID」；订单明细里也是它，用来对订单 |
| `itemEditUrl` | `seller.kuajingmaihuo.com/...product-edit?productId=` | 「后台链接」（卖家中心编辑页，不是买家前台链接） |
| `status` / `reason` | 结果 / 失败原因 | 「发布失败」；实测见过「标题含不合规词」「图片链接 502」「限流」 |
| `gmtCreate` / `gmtModified` | 提交时间 / 结束时间（北京时间） | 上架时间 = 第一条成功记录的结束时间；两者之差是发布耗时 |
| `breadcrumb` / `cid` | 类目路径 / 类目 ID | 「类目」，按类目分析 |
| `site` / `siteName` | 站点（美国） | 以后多站点时用 |
| `isRenewItem` | 是否翻新 | 只存不用 |

## B. 店铺授权（现在就有数据）

接口 `/open/v1/product/shop/shop/get_shop_list`（`platform=pddkjChoice`）：给出 `status`（授权状态）、`gmtExpire`（授权到期）、`gmtLastAuth`（最近授权时间）。

- **实测**：1店到期 2026-12-10，2店 2027-01-11，3店 / 4店 2027-01-21。11-07 重新授权后，四家店的 `gmtLastAuth` 都变成了 11-07 12:1x–12:2x。
- 用途：剩不到 14 天时，「POD 待办」提醒去妙手重新授权。商品 Token 有效期 90 天。

## C. 订单包裹（11-07 起有数据）

接口 `/open/v1/order/package/fetch/search_package_list`，一个包裹带多行明细（`items`）。

- **实测**：
  - 授权后几分钟内同步进 1292 个包裹（1234 单），目前只有 1店、2店有单。
  - 订单最早是 09-04，币种全是人民币，收件国家全是 US。
  - 订单状态：完成 / 退货 / 取消 / 待签收 / 待发货 / 退款中。
  - 履约方式：平台物流约 93%，其余是自发货。
- **限制（实测，文档里没写）**：
  - 每页 10–200 条。
  - 不带时间条件可以全量翻；带创建时间时，窗口不能超过 15 天。
  - 查不到数据时返回 `fail` +「没有符合条件的数据」，而且不校验参数（乱填平台也只是返回没数据）。

| 字段 | 实测 | 记来干什么 |
| --- | --- | --- |
| `orderInfo.gmtOrderStart` / `gmtPay` | 都有，两个时间相同 | 首单时间（动销）、日销量 |
| `gmtLastDelivery` / `gmtDelivery` | 有 / 已发的有 | 发货时长（发货 − 支付） |
| `gmtFinish` / `gmtSettlement` / `gmtRefund` | **从来不填** | — |
| `appOrderStatus` / `platformOrderStatus` | finished / returned / cancelled / … | 取消不算销量；取消件数 |
| 订单金额、实付、回款、佣金、运费 | **半托订单全空** | 算不了利润 |
| `items[].discountedPrice` / `originalPrice` | 人民币，就是申报价（299 / 210，少数为 0） | 销售额 = 申报价 × 件数 |
| `items[].quantity` | 有 | 销量 |
| `items[].skuSubName` | 尺码，写法有多种语言（`60*80in` / `60*80 pulgadas` / `50*60英寸`） | 尺码结构，归一成 `60*80` |
| `items[].platformItemId` | 都有（= 发布记录的 productId） | 认是哪一款（首选） |
| `items[].platformOuterSkuId` | 都有，就是我们的货号（FLR0089） | 认是哪一款（备选） |
| `items[].platformItemNum` | 约三分之一为空 | 最后才用 |
| 收件人 `consigneeInfo` | 有姓名、电话、地址 | **只存国家 / 州 / 城市**，其余不落库 |
| `fulfillmentType` | 平台物流 / 自发货 | 只存 |
| 物流商、运单号 | 有 | 运单号不存 |

## D. 售后

- **退货退款列表** `/open/v1/order/after_sales/fetch/order_return_list`：
  - 必须带平台 `pddkjChoice`，每页最多 50 条（实测）。
  - 实测 67 条，全是 1店：退货退款 35、仅退款 32。
  - 原因前几位：投递失败 18、描述不准确 14、发错货 9、没收到包裹 8、有缺陷 6、误购 4、太小 3。
  - 退款金额都是 0.00，不能用。
  - 部分售后单的明细是空的，要按订单号对到订单明细，才知道是哪一款。
- **取消订单列表** `order_cancel_list`：实测返回的其实是全量订单清单（各种状态都有，原因、时间都是空的），不能当取消记录用。取消直接看订单状态。

## E. 不接的

- ERP 仓储那一组：商品 / SKU 列表、商品销售数据、周转（周转天数、动销率）、库存、安全库存、备货建议、出入库。这一组都以「妙手 ERP 商品 + 平台 SKU 配对」为前提，POD 没有建商品，本账号商品数为 0，统计也是 0。
- 采购单、供应商：和 POD 无关。
- 物流轨迹：要算妥投时效时再接（按包裹逐个查，量大）。

## F. 妙手拿不到的

- Temu 侧的在售 / 下架 / 审核驳回、核价、活动、调价、库存。
- 流量：曝光、点击、访客、转化、加购。
- 评价与星级、广告。
- 买家前台的商品链接。

这些以后走 Temu 官方 Partner 接口（mooya `temu_open.py`，等用户建应用、给店铺授权），或者在「已上架的款」里人工填。

## 指标口径

| 指标 | 口径 | 飞书列 |
| --- | --- | --- |
| 上架时间 | 这家店这个货号第一条成功发布记录的结束时间；没有发布记录的老款沿用底账上架时间 | 上架时间（「上架日期」照旧按它归周） |
| 动销时间 | 第一笔没取消的订单的下单时间 | 首单时间 |
| 动销天数 | 首单时间 − 上架时间（天，一位小数）；空 = 还没卖出 | 动销天数 |
| 销量 | 没取消的明细件数之和；退货单独记、不扣 | 累计销量（订单同步上了的店改由程序写） |
| 近 7 / 30 天销量 | 北京时间自然日滚动，每天重算 | 近 7 天销量 / 近 30 天销量 |
| 订单数 | 没取消的订单号去重 | 订单数 |
| 销售额 | 明细折扣价（申报价，人民币）× 件数 | 累计销售额 |
| 售后件数 | 成功的售后件数（退货退款 + 仅退款）；原因取前三 | 售后件数 / 售后原因 |
| 取消件数 | 订单状态是取消的件数 | 取消件数 |
| 最近一单 | 最后一笔没取消的订单的下单时间 | 最近一单 |
| 尺码结构、收件国家、发货时长中位数 | 按件数 / 按小时 | 只在库里（`monitor_json`） |

## 数据落在哪

- mooya 生产库：
  - `temu_publish_tasks`：每条发布记录。
  - `temu_order_lines`：每行订单明细，不存收件人。
  - `temu_after_sales`：每张售后单的每个 SKU。
  - `temu_sync_state`：同步游标。
- 底账 `temu_listed_products` 的监控列：`published_at`、`platform_item_id`、`seller_url`、`category_path`、`publish_failures`、`last_publish_error`、`first_order_at`、`last_order_at`、`orders_total`、`units_total`、`units_7d`、`units_30d`、`order_revenue`、`after_sales_units`、`cancel_units`、`monitor_json`。
- 店铺 `temu_stores`：`auth_status`、`auth_expires_at`、`last_order_at`、`orders_seen_at`。
- deer-flow 按底账写飞书的「已上架的款」和精作款每天的表，列见上表。

## 后期分析：可以直接问的问题与示例 SQL（mooya 库，时间都是 UTC）

- 上架后 7 / 14 / 30 天内卖出过的款占多少（动销率），按店、按上架周、按主图类型、按类目分。
- 动销天数分布：多少款 3 天内出单、多少款 30 天没出单。
- 首单之后的销量曲线：哪些款越卖越快。
- 尺码结构（哪个尺码卖得最多）、售后原因排行、投递失败集中在哪几款。

```sql
-- 上架后 N 天内动销的款占比（按店、按上架周）
SELECT store_key,
       date_trunc('week', published_at + interval '8 hours') AS week,
       count(*) AS listed,
       count(*) FILTER (WHERE first_order_at <= published_at + interval '7 days') AS sold_7d,
       count(*) FILTER (WHERE first_order_at <= published_at + interval '30 days') AS sold_30d
FROM temu_listed_products
WHERE published_at IS NOT NULL
GROUP BY 1, 2 ORDER BY 2 DESC, 1;

-- 每款每天的销量（日销曲线）
SELECT code, (ordered_at + interval '8 hours')::date AS day, sum(quantity) AS units
FROM temu_order_lines
WHERE order_status <> 'cancelled' AND code IS NOT NULL
GROUP BY 1, 2 ORDER BY 1, 2;

-- 尺码结构
SELECT size, sum(quantity) AS units FROM temu_order_lines
WHERE order_status <> 'cancelled' GROUP BY 1 ORDER BY 2 DESC;

-- 售后原因排行（成功的）
SELECT reason, reverse_type, count(*) FROM temu_after_sales
WHERE status = 'success' GROUP BY 1, 2 ORDER BY 3 DESC;
```

素材、任务、主图类型、图位在底账 `snapshot_json` 里（`label` / `task` / `main_kind` / `image_order`），可以和上面这些拼起来看哪类设计卖得好。
