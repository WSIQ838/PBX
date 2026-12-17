/* The PBX never caches authenticated pages, configuration, credentials, or audio.
   Offline mode only tells users to reconnect. No background telephony. */
self.addEventListener("install",()=>self.skipWaiting());
self.addEventListener("activate",event=>event.waitUntil(self.clients.claim()));
self.addEventListener("fetch",event=>{
  if(event.request.mode!=="navigate"||new URL(event.request.url).origin!==self.location.origin)return;
  event.respondWith(fetch(event.request).catch(()=>new Response(
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>PBX offline</title><h1>PBX is offline</h1><p>Reconnect to your private PBX network and reopen the app. Calling and emergency services are unavailable.</p></html>',
    {status:503,headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"no-store","Content-Security-Policy":"default-src \'none\'; frame-ancestors \'none\'"}})));
});
