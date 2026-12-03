const storage = chrome.storage.session;
const prefix = 'warehouse:';

async function accessWarehouseCache(tabId, code, entry) {
  const key = `${prefix}${tabId}:${code}`;
  if (entry) {
    await storage.set({ [key]: entry });
    return;
  }
  const saved = (await storage.get(key))[key];
  if (saved?.expires > Date.now()) return saved;
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (message?.type !== 'warehouse-cache' || !Number.isInteger(sender.tab?.id) ||
      !/^\d+$/.test(message.code)) return;
  accessWarehouseCache(sender.tab.id, message.code, message.entry)
    .then(result => respond(result ?? null), () => respond(null));
  return true;
});

chrome.tabs.onRemoved.addListener(async tabId => {
  const tabPrefix = `${prefix}${tabId}:`;
  const entries = await storage.get(null);
  await storage.remove(Object.keys(entries).filter(key => key.startsWith(tabPrefix)));
});
