// Browser phone controller. No credentials are written to storage or logged.
// Exact, server-issued dial forms only; never pass an arbitrary URI or permit
// external transfer via this opt-in third argument.
export function approvedExternalDialNumber(value, approved) {
  return typeof value==="string"&&/^\+?[0-9]{7,15}$/.test(value)&&
    Array.isArray(approved)&&approved.includes(value);
}
export function dialTarget(value, domain, approved) {
  const n = value.trim();
  if (approvedExternalDialNumber(n,approved)) return "sip:" + n + "@" + domain;
  if (!/^(?:[1-9][0-9]{2,3}|\*(?:43|97|8|4[5-9][1-9][0-9]{2,3}|5[123][1-9][0-9]{2,3}\*[1-9][0-9]{2,3}))$/.test(n) ||
      /^(?:911|933|112|999|988)$/.test(n)) throw Error("Enter an internal extension, supported feature code, or approved carrier number.");
  return "sip:" + n + "@" + domain;
}
// Number preparation never sends DTMF or originates a call. The existing
// dialTarget validator remains authoritative when the explicit Call action runs.
export function editDialNumber(value, key, external=false) {
  if(key==="clear")return "";
  if(key==="backspace")return value.slice(0,-1);
  if(external&&value===""&&key==="+")return "+";
  if(typeof key==="string"&&/^[0-9*#]$/.test(key)&&
    (external ? /^\+?[0-9*#]{0,14}$/.test(value)&&value.length<16 : /^[0-9*#]{0,11}$/.test(value)))return value+key;
  return value;
}
// Directory navigation prepares an internal extension, never a feature code,
// emergency number, external phone or automatic call.
export function directoryDialNumber(value,profile) {
  if(typeof value!=="string" || !/^[1-9][0-9]{2,3}$/.test(value) || value===profile.extension)return "";
  try{dialTarget(value,profile.sip_domain);return value;}catch{return "";}
}
