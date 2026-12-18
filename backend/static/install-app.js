// Register only when HTTPS is served with a trusted certificate. No background calling.
if(location.protocol==="https:" && window.isSecureContext && "serviceWorker" in navigator){
  navigator.serviceWorker.register("/sw.js",{scope:"/"}).catch(()=>{});
}
