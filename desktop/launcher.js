'use strict';
const form = document.querySelector('#connection');
const address = document.querySelector('#address');
const button = form.querySelector('button');
const status = document.querySelector('#status');
form.addEventListener('submit', async event => {
  event.preventDefault();
  button.disabled = true;
  status.textContent = 'Connecting…';
  try {
    const result = await window.pbxClient.connect(address.value.trim());
    status.textContent = result.ok ? '' : result.error;
    if (result.ok) address.value = '';
  } catch {status.textContent = 'Connection failed. Try again.';}
  finally {button.disabled = false;}
});
