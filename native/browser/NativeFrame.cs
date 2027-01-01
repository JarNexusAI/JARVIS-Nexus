// Native Messaging transport contract. No browser operation or command execution.
// The real browser host and app relay are not registered or connected by this fixture.
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace Jarvis.NativeBroker {
 public sealed class FrameRejected : Exception { public FrameRejected():base("NATIVE_FRAME_REJECTED"){} }
 public static class NativeFrame {
  public const int MaxFrame=4096;
  public const string ExtensionId="jhmoloknafpfdnkfiolbaoclhglogmnk";
  public const string HostName="com.jarvis.browser_association";
  public const string Version="1.0.16";
  public const string Protocol="jarvis-native-association-v1";
  static readonly UTF8Encoding Utf8=new UTF8Encoding(false,true);
  static readonly Regex P=new Regex(@"\A[A-Za-z0-9_-]{32}\z",RegexOptions.CultureInvariant);
  static readonly Regex H=new Regex(@"\A[0-9a-f]{64}\z",RegexOptions.CultureInvariant);
  static readonly Regex B=new Regex(@"\A[A-Za-z0-9_-]{32,96}\z",RegexOptions.CultureInvariant);
  static readonly Regex N=new Regex(@"\A[1-9][0-9]{0,9}\z",RegexOptions.CultureInvariant);
  static readonly HashSet<string> Errors=new HashSet<string>(new[]{"APP_OFFLINE","DENIED","BUSY","EXPIRED","PEER_MISMATCH","NOT_ASSOCIATED","REVOKE_UNCONFIRMED","WINDOW_UNAVAILABLE","PROTOCOL_MISMATCH","NATIVE_FRAME_REJECTED"},StringComparer.Ordinal);
  public static bool ExactOrigin(string[] args) {
   if(args==null||args.Length<1||args.Length>2)return false;
   // Chromium serializes the caller as an extension origin. No host/subpath/wildcard.
   string o="chrome-extension://"+ExtensionId;
   if(args[0]!=o&&args[0]!=o+"/")return false;
   if(args.Length==2){
    const string prefix="--parent-window=";
    ulong window;
    if(!args[1].StartsWith(prefix,StringComparison.Ordinal)||!UInt64.TryParse(args[1].Substring(prefix.Length),out window)||
       args[1].Substring(prefix.Length)!=window.ToString(System.Globalization.CultureInfo.InvariantCulture))return false;
   }
   // Parent-window value is advisory only. It never grants window authority.
   return true;
  }
  static void ReadExact(Stream s,byte[] b,int start,int count){
   while(count>0){int n=s.Read(b,start,count);if(n<=0)throw new FrameRejected();start+=n;count-=n;}
  }
  public static string Read(Stream s){
   if(s==null||!s.CanRead)throw new FrameRejected();
   byte[] h=new byte[4];int x=s.ReadByte();if(x<0)return null;
   h[0]=(byte)x;ReadExact(s,h,1,3);
   uint n=(uint)(h[0]|((uint)h[1]<<8)|((uint)h[2]<<16)|((uint)h[3]<<24));
   if(n==0||n>MaxFrame)throw new FrameRejected();
   var body=new byte[n];try{ReadExact(s,body,0,body.Length);return Utf8.GetString(body);}
   catch(DecoderFallbackException){throw new FrameRejected();}
   finally{Array.Clear(body,0,body.Length);}
  }
  public static void Write(Stream s,string json) {
   if(s==null||!s.CanWrite||json==null)throw new FrameRejected();
   byte[] body=Utf8.GetBytes(json);
   try{
    if(body.Length==0||body.Length>MaxFrame)throw new FrameRejected();
    int n=body.Length;byte[] h={(byte)n,(byte)(n>>8),(byte)(n>>16),(byte)(n>>24)};
    s.Write(h,0,h.Length);s.Write(body,0,body.Length);s.Flush();
   }finally{Array.Clear(body,0,body.Length);}
  }
  // Strict flat JSON: fields are canonical ASCII tokens only, no escapes,
  // duplicate keys, arrays, nested objects, numbers, null or arbitrary text.
  // Native association messages never need prose or browser page contents.
  static void White(string s,ref int i){while(i<s.Length&&(s[i]==' '||s[i]=='\t'||s[i]=='\n'||s[i]=='\r'))i++;}
  static void Expect(string s,ref int i,char c){White(s,ref i);if(i>=s.Length||s[i++]!=c)throw new FrameRejected();}
  static string Token(string s,ref int i) {
   White(s,ref i);if(i>=s.Length||s[i++]!='"')throw new FrameRejected();
   int begin=i;
   while(i<s.Length&&s[i]!='"'){
    char c=s[i++];if(c<33||c>126||c=='\\'||c=='|'||i-begin>128)throw new FrameRejected();
   }
   if(i>=s.Length||i==begin)throw new FrameRejected();
   string result=s.Substring(begin,i-begin);i++;return result;
  }
  public static Dictionary<string,string> Parse(string s){
   if(string.IsNullOrEmpty(s)||s.Length>MaxFrame)throw new FrameRejected();
   int i=0;Expect(s,ref i,'{');var fields=new Dictionary<string,string>(StringComparer.Ordinal);
   White(s,ref i);
   if(i<s.Length&&s[i]=='}'){i++;White(s,ref i);if(i!=s.Length)throw new FrameRejected();return fields;}
   while(true){
    var key=Token(s,ref i);if(key.Length>24||fields.ContainsKey(key)||fields.Count>=12)throw new FrameRejected();
    Expect(s,ref i,':');fields.Add(key,Token(s,ref i));White(s,ref i);
    if(i>=s.Length)throw new FrameRejected();char c=s[i++];if(c=='}')break;if(c!=',')throw new FrameRejected();
   }
   White(s,ref i);if(i!=s.Length)throw new FrameRejected();return fields;
  }
  static bool Keys(Dictionary<string,string> f,params string[] exact){return f.Count==exact.Length&&exact.All(f.ContainsKey);}
  static bool Valid(Dictionary<string,string> f,string k,Regex re){string v;return f.TryGetValue(k,out v)&&re.IsMatch(v);}
  static bool Value(Dictionary<string,string> f,string key,string value){string s;return f.TryGetValue(key,out s)&&s==value;}
  static bool ExactTarget(Dictionary<string,string> f){
   int window,tab;return Valid(f,"client",B)&&Valid(f,"window",N)&&Valid(f,"tab",N)&&Int32.TryParse(f["window"],out window)&&window>0&&Int32.TryParse(f["tab"],out tab)&&tab>0;
  }
  public static Dictionary<string,string> Request(string raw){
   var f=Parse(raw);string op;
   if(!f.TryGetValue("op",out op)||!Value(f,"version",Version)||!Value(f,"protocol",Protocol)||!Valid(f,"profile",P))throw new FrameRejected();
   bool ok=false;
   if(op=="enroll"){
    ok=Keys(f,"op","profile","version","protocol","nonce","client","window","tab")&&Valid(f,"nonce",H)&&ExactTarget(f);
   }else if(op=="challenge"){
    ok=Keys(f,"op","profile","version","protocol","nonce","client","window","tab","purpose")&&Valid(f,"nonce",H)&&ExactTarget(f)
       &&(Value(f,"purpose","pair")||Value(f,"purpose","revoke"));
   }else if(op=="complete"||op=="revoke"){
    // The app verifies proof and purpose in a one-use pending challenge.
    ok=Keys(f,"op","profile","version","protocol","nonce","proof","client","window","tab")&&Valid(f,"nonce",H)&&Valid(f,"proof",H)&&ExactTarget(f);
   }
   if(!ok)throw new FrameRejected();return f;
  }
  public static Dictionary<string,string> Response(string raw,string op){
   var f=Parse(raw);string status;
   if(!f.TryGetValue("status",out status))throw new FrameRejected();
   bool ok=false;
   if(status=="error"){
    ok=Keys(f,"status","code")&&Errors.Contains(f["code"]);
   }else if(status=="enrolled"&&op=="enroll"){
    // App may return durable credential only after its own visible confirmation.
    ok=Keys(f,"status","epoch","credential")&&Valid(f,"epoch",H)&&Valid(f,"credential",H);
   }else if(status=="challenge"&&op=="challenge"){
    ok=Keys(f,"status","epoch","server_nonce","server_proof")&&Valid(f,"epoch",H)&&Valid(f,"server_nonce",H)&&Valid(f,"server_proof",H);
   }else if(status=="bound"&&op=="complete"){
    ok=Keys(f,"status","ticket")&&Valid(f,"ticket",B);
   }else if(status=="revoked"&&op=="revoke"){ok=Keys(f,"status");}
   if(!ok)throw new FrameRejected();return f;
  }
  public static string Canonical(Dictionary<string,string> f){
   if(f==null||f.Count>12)throw new FrameRejected();
   foreach(var pair in f)if(string.IsNullOrEmpty(pair.Key)||string.IsNullOrEmpty(pair.Value)||
      pair.Key.Length>24||pair.Value.Length>128||
      pair.Key.Any(c=>c<33||c>126||c=='"'||c=='\\'||c=='|')||
      pair.Value.Any(c=>c<33||c>126||c=='"'||c=='\\'||c=='|'))throw new FrameRejected();
   return "{"+String.Join(",",f.OrderBy(x=>x.Key,StringComparer.Ordinal).Select(x=>"\""+x.Key+"\":\""+x.Value+"\""))+"}";
  }
  public static string Error(string code){return Canonical(new Dictionary<string,string>{{"status","error"},{"code",Errors.Contains(code)?code:"NATIVE_FRAME_REJECTED"}});}
 }
}
