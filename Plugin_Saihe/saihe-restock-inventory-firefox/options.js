const port = document.querySelector('#port');
const localKey = document.querySelector('#localKey');
const status = document.querySelector('output');

browser.storage.local.get({ port: 8765, localKey: '' }).then(settings => {
  port.value = settings.port;
  localKey.value = settings.localKey;
});

document.querySelector('form').addEventListener('submit', async event => {
  event.preventDefault();
  if (!localKey.value.trim()) {
    status.textContent = '请输入本地授权密钥';
    return;
  }
  await browser.storage.local.set({ port: port.valueAsNumber, localKey: localKey.value.trim() });
  status.textContent = '已保存，请刷新赛盒备货单页面';
});
