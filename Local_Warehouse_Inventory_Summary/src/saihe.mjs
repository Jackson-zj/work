const API_ROOT = "https://erpopenplatform.irobotbox.com";
const INVENTORY_PATH = "/api/Product/ProductInfo/GetBatchProductInventory";

const RETRY_CODES = new Set(['ECONNRESET', 'EAI_AGAIN', 'ETIMEDOUT', 'UND_ERR_CONNECT_TIMEOUT', 'UND_ERR_HEADERS_TIMEOUT', 'UND_ERR_BODY_TIMEOUT', 'UND_ERR_SOCKET', 'TIMEOUT']);
const RETRY_STATUS = new Set([429, 502, 503, 504]);

async function postJson(path, body, token, options = {}) {
  const { fetchFn = globalThis.fetch, sleep = ms => new Promise(resolve => setTimeout(resolve, ms)), logger = message => console.error(message), timeoutMs = 60000 } = options;
  const context = `${path}${body.input ? ` 库存第 ${body.input.currentPage} 页` : ''}`;
  for (let attempt = 1; attempt <= 4; attempt++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(Object.assign(new Error('TIMEOUT'), { code: 'TIMEOUT' })), timeoutMs);
    let failure;
    try {
      const response = await fetchFn(`${API_ROOT}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      if (RETRY_STATUS.has(response.status)) {
        await response.body?.cancel();
        throw Object.assign(new Error(`HTTP ${response.status}`), { status: response.status });
      }
      const text = await response.text();
      if (!response.ok) throw Object.assign(new Error(`HTTP ${response.status}`), { status: response.status });
      let parsed;
      try { parsed = JSON.parse(text); } catch { throw Object.assign(new Error('赛盒返回非 JSON'), { code: 'INVALID_JSON' }); }
      return parsed;
    } catch (error) {
      const code = controller.signal.aborted ? 'TIMEOUT' : error.cause?.code ?? error.code;
      const label = error.status ? `HTTP ${error.status}` : code ?? 'REQUEST_FAILED';
      if (!RETRY_STATUS.has(error.status) && !RETRY_CODES.has(code)) {
        throw new Error(`赛盒 ${context} 请求失败（尝试 ${attempt}/4）：${label}`, { cause: error });
      }
      failure = { error, label };
    } finally {
      clearTimeout(timer);
    }
    if (attempt === 4) throw new Error(`赛盒 ${context} 请求失败（尝试 4/4）：${failure.label}`, { cause: failure.error });
    const delay = 2000 * 2 ** (attempt - 1);
    logger(`[WARN] 赛盒 ${context} 尝试 ${attempt}/4 失败：${failure.label}；${delay / 1000} 秒后重试`);
    await sleep(delay);
  }
}

export async function getSaiheToken({ customerId, clientId, clientSecret, requestOptions }) {
  const response = await postJson("/api/Authorize/Auth/GetToken", { customerId, clientId, clientSecret }, undefined, requestOptions);
  const status = response.status ?? response.Status;
  const token = response.token ?? response.Token;
  if (status !== "success" || !token) throw new Error(`赛盒鉴权失败：${status ?? "unknown"} ${response.message ?? response.Message ?? ""}`.trim());
  return token;
}

export async function fetchInventory({ customerId, warehouseIds, token, pageSize = 500, requestOptions }) {
  const rows = [];
  let currentPage = 1;
  let totalPages = 1;
  let totalCount = 0;
  do {
    const response = await postJson(INVENTORY_PATH, {
      language: "zh_CN",
      input: {
        customerID: customerId, startTime: "", endTime: "", sku: "", clientSKU: "",
        warehouseID: warehouseIds.join(","), orderSourceSKU: "", orderSourceID: 0,
        asin: "", fnsku: "", pageSize, currentPage,
      },
    }, token, requestOptions);
    if (response.status !== "success") throw new Error(`赛盒库存第 ${currentPage} 页失败：${response.message ?? response.status}`);
    const data = response.data;
    if (!data || !Array.isArray(data.ProductInventoryList)) throw new Error(`赛盒库存第 ${currentPage} 页缺少 ProductInventoryList`);
    rows.push(...data.ProductInventoryList);
    totalPages = Math.max(1, Number(data.TotalPages ?? 1));
    totalCount = Number(data.TotalCount ?? 0);
    currentPage += 1;
  } while (currentPage <= totalPages);
  if (rows.length !== totalCount) throw new Error(`赛盒库存行数不一致：收到 ${rows.length}，接口声明 ${totalCount}`);
  return rows;
}
