'use strict';

function validateOrigin(value) {
  if (typeof value !== 'string' || value.length > 512 || /[\s\\]/.test(value)) throw new Error('Enter a valid HTTPS server address.');
  let url;
  try { url = new URL(value); } catch { throw new Error('Enter a valid HTTPS server address.'); }
  if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash ||
      !/^https:\/\//i.test(value) || !/^https:\/\/[^/?#]+\/?$/i.test(value)) {
    throw new Error('Use an HTTPS origin only, without a path, credentials, query or fragment.');
  }
  return url.origin;
}
function sameOrigin(value, origin) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password && url.origin === origin;
  } catch { return false; }
}
function allowMediaRequest(permission, details, origin) {
  return permission === 'media' && details?.isMainFrame === true &&
    sameOrigin(details.requestingUrl, origin) &&
    Array.isArray(details.mediaTypes) && details.mediaTypes.length === 1 && details.mediaTypes[0] === 'audio';
}
function allowMediaCheck(permission, requestingOrigin, details, origin) {
  return permission === 'media' && details?.isMainFrame === true &&
    sameOrigin(requestingOrigin, origin) && sameOrigin(details.requestingUrl, origin) &&
    details.mediaType === 'audio';
}
module.exports = { validateOrigin, sameOrigin, allowMediaRequest, allowMediaCheck };
