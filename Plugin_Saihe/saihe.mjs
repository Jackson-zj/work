const baseUrl = 'https://erpopenplatform.irobotbox.com';

async function postJson(path, body, headers = {}) {
  const response = await fetch(baseUrl + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify(body),
    redirect: 'error',
    signal: AbortSignal.timeout(8000),
  });
  if (!response.ok) throw Object.assign(new Error('赛盒接口请求失败'), { status: response.status });
  return response.json();
}

function createAuthorizedPost(config, post) {
  let credential;
  let refreshing;

  async function getCredential() {
    if (credential?.expiresAt > Date.now()) return credential;
    refreshing ??= post('/api/Authorize/Auth/GetToken', {
      customerId: config.customerId,
      clientId: config.clientId,
      clientSecret: config.clientSecret,
    }).then(result => {
      const token = config.tokenPath.split('.').reduce((value, key) => value?.[key], result);
      if (typeof token !== 'string' || !token.trim()) throw new Error('取 Token 失败，请检查认证配置');
      credential = { token, expiresAt: Date.now() + (config.tokenCacheSeconds ?? 300) * 1000 };
      return credential;
    }).finally(() => { refreshing = undefined; });
    return refreshing;
  }

  return async function query(path, input) {
    const send = auth => post(path, { language: 'zh_CN', input }, {
      [config.authHeader]: config.authPrefix + auth.token,
    });
    const auth = await getCredential();
    try {
      return await send(auth);
    } catch (error) {
      if (error.status !== 401) throw error;
      if (credential === auth) credential = undefined;
      return send(await getCredential());
    }
  }
}

export function createLookup(config, post = postJson) {
  const query = createAuthorizedPost(config, post);

  return async function lookup(purchaseCode, singleNo = '') {
    const warehouses = new Set();
    const cursors = new Set();
    let nextToken = 0;
    do {
      if (cursors.has(nextToken) || cursors.size >= 20) throw new Error('赛盒分页异常');
      cursors.add(nextToken);
      const input = {
        customerID: config.customerId, p_Code: purchaseCode, single_NO: singleNo,
        codeNum: '', wareHouseID: '', sku: '', clientSKU: '',
        startTime: config.startTime, endTime: config.endTime, nextToken,
      };
      const result = await query('/api/Warehouse/WareHouse/GetCheckListDetailList', input);
      const rows = result?.data?.CheckListDetailList;
      if (!Array.isArray(rows)) throw new Error('赛盒未返回质检明细列表');
      for (const row of rows) {
        if (String(row?.P_Code) !== purchaseCode || (singleNo && String(row.Single_NO) !== singleNo)) continue;
        const warehouse = typeof row.WareHouseName === 'string' && row.WareHouseName.trim();
        if (warehouse) warehouses.add(warehouse);
      }
      nextToken = result.data.nextToken ?? 0;
      if (nextToken === '0') nextToken = 0;
      if (typeof nextToken !== 'number' && typeof nextToken !== 'string') throw new Error('赛盒分页标记无效');
    } while (nextToken);
    return [...warehouses];
  };
}

const warehouseShortNames = ['退税', '复聚', '霸启', '用鸿', '界雅'];

function inventoryQuantity(count) {
  const isNumeric = typeof count === 'number' || typeof count === 'string' && /^-?\d+$/.test(count.trim());
  if (!isNumeric || !Number.isSafeInteger(Number(count))) throw new Error('赛盒库存数量无效');
  return Number(count);
}

export function createInventoryLookup(config, post = postJson) {
  const query = createAuthorizedPost(config, post);
  return async function lookup(clientSKU) {
    const result = await query('/api/Product/ProductInfo/GetBatchProductInventory', {
      customerID: config.customerId,
      startTime: '', endTime: '', sku: '', clientSKU,
      warehouseID: '275,3708,3780,3781,3782,3783',
      orderSourceSKU: '', orderSourceID: 0, asin: '', fnsku: '',
      pageSize: 0, currentPage: 0,
    });
    const rows = result?.data?.ProductInventoryList;
    if (!Array.isArray(rows)) throw new Error('赛盒未返回库存列表');
    const inventory = new Map();
    for (const row of rows) {
      if (row?.ClientSKU && row.ClientSKU.trim() !== clientSKU) continue;
      const name = row?.WareHouseName?.trim();
      if (!name) throw new Error('赛盒仓库名称无效');
      const shortName = warehouseShortNames.find(word => name.includes(word));
      inventory.set(name, {
        name: shortName ? shortName + '仓' : name,
        good: inventoryQuantity(row.GoodNum),
        processing: inventoryQuantity(row.ProcessingNum),
      });
    }
    return [...inventory.values()];
  };
}
