// Internal bounded stdio adapter for app-owned CredentialTrustStore.
// Production usage: --stdio-v1 [--steam]. No secret passed on command line.
// No enumeration of credentials; no browser or registry actions.
using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using Jarvis.NativeBroker;
using Jarvis.BrowserTrust;
class TrustCtl {
 static readonly Regex H=new Regex(@"\A[0-9a-f]{64}\z");
 static readonly Regex P=new Regex(@"\A[A-Za-z0-9_-]{32}\z");
 static bool Exact(Dictionary<string,string> f,params string[] ks){return f.Count==ks.Length&&ks.All(f.ContainsKey);}
 static byte[] Key(string h){
  if(!H.IsMatch(h??""))throw new FrameRejected();
  return Enumerable.Range(0,32).Select(i=>Convert.ToByte(h.Substring(i*2,2),16)).ToArray();
 }
 static string Expected(string e){if(e=="none")return null;if(!H.IsMatch(e??""))throw new FrameRejected();return e;}
 static Dictionary<string,string> Handle(CredentialTrustStore store,Dictionary<string,string> f,bool testing){
  string op;if(!f.TryGetValue("op",out op))throw new FrameRejected();
  if(op=="snapshot"&&Exact(f,"op")){
   var s=store.ReadSnapshot();
   if(s.Epoch==null)return new Dictionary<string,string>{{"status","ok"},{"state","absent"}};
   if(s.Peer==null)return new Dictionary<string,string>{{"status","ok"},{"state","tombstone"},{"epoch",s.Epoch}};
   var key=s.Peer.CopyKey();
   try{return new Dictionary<string,string>{{"status","ok"},{"state","active"},{"epoch",s.Epoch},{"profile",s.Peer.Profile},{"extension",s.Peer.Extension},{"key",BitConverter.ToString(key).Replace("-","").ToLowerInvariant()}};}
   finally{Array.Clear(key,0,key.Length);}
  }
  if(op=="install"&&Exact(f,"op","profile","extension","epoch","key","expected","approved")){
   if(f["extension"]!=NativeFrame.ExtensionId||!P.IsMatch(f["profile"])||!H.IsMatch(f["epoch"])||f["approved"]!="yes")throw new FrameRejected();
   var key=Key(f["key"]);
   try{
    bool ok=store.Install(new Association(f["profile"],f["extension"],f["epoch"],key),Expected(f["expected"]),true);
    return new Dictionary<string,string>{{"status",ok?"ok":"conflict"}};
   }finally{Array.Clear(key,0,key.Length);}
  }
  if(op=="revoke"&&Exact(f,"op","expected","approved")){
   if(f["approved"]!="yes"||!H.IsMatch(f["expected"]))throw new FrameRejected();
   bool ok=store.Revoke(f["expected"],true);
   return new Dictionary<string,string>{{"status",ok?"ok":"conflict"}};
  }
#if TRUST_FIXTURE
  if(testing&&op=="cleanup"&&Exact(f,"op"))
   return new Dictionary<string,string>{{"status",store.RemoveFixture()?"ok":"error"}};
#endif
  throw new FrameRejected();
 }
 static int Main(string[] args){
  var output=Console.OpenStandardOutput();
  try{
   bool testing=false;CredentialTrustStore store;
   if(args.Length==1&&args[0]=="--stdio-v1")store=new CredentialTrustStore();
   else if(args.Length==2&&args[0]=="--stdio-v1"&&args[1]=="--steam")store=new CredentialTrustStore(true);
#if TRUST_FIXTURE
   else if(args.Length==2&&args[0]=="--fixture"){testing=true;store=new CredentialTrustStore(args[1],true);}
#endif
   else return 2;
   var input=Console.OpenStandardInput();string raw=NativeFrame.Read(input);
   if(raw==null||input.ReadByte()!=-1)throw new FrameRejected(); // exactly one bounded message, caller closes stdin
   var f=NativeFrame.Parse(raw);
   string result=NativeFrame.Canonical(Handle(store,f,testing));
   NativeFrame.Write(output,result);return 0;
  }catch{try{NativeFrame.Write(output,"{\"status\":\"error\"}");}catch{}return 1;}
 }
}
