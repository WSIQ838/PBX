// SIP.js may include raw SIP messages, addresses and credentials in log text.
// Emit only a fixed category for selected protocol/transport problems.
export function signalingDiagnostic(level,category,content){
  if(!["warn","error"].includes(level)||typeof content!=="string")return "";
  if(category==="sip.Parser")return "parse-rejected";
  if(category==="sip.UserAgent"){
    if(content==="Failed to parse incoming message. Dropping.")return "parse-rejected";
    if(/request while stopped\. Dropping\.$/.test(content))return "agent-stopped";
    if(content.includes("missing mandatory header field"))return "missing-header";
    if(content.includes("Via sent-by"))return "via-mismatch";
    if(content.includes("Content-Length"))return "content-length";
  }
  if(category==="sip.user-agent-core"&&content==="Request-URI does not point to us.")return "uri-mismatch";
  if(category==="sip.Transport"&&level==="error")return "transport-error";
  return "";
}
