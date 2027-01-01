// Candidate alternative to filesystem storage: Windows Credential Manager,
// exact app-owned target, current-user DPAPI, no enumeration of user credentials.
// This is an isolated storage component; not registered or integrated with a browser.
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Security.AccessControl;
using System.Runtime.InteropServices;
using System.Threading;
using System.Text.RegularExpressions;

namespace Jarvis.BrowserTrust {
 public sealed class CredentialTrustStore {
  const uint Generic=1, PersistLocalMachine=2;
  const int Missing=1168, MaxCipher=2560, ActiveSize=165, TombstoneSize=69;
  static readonly byte[] Magic=Encoding.ASCII.GetBytes("JBC1");
  static readonly byte[] Entropy=Encoding.ASCII.GetBytes("JARVIS/browser-credential/DPAPI/v1");
  static readonly Regex FixtureName=new Regex(@"\AJARVIS/browser-association/fixture/[0-9a-f]{32}\z",RegexOptions.CultureInvariant);
  readonly string target,mutexName;
  readonly SecurityIdentifier user,system;
  [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
  struct CREDENTIAL {
   public uint Flags,Type;public IntPtr TargetName,Comment;
   public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
   public uint CredentialBlobSize;public IntPtr CredentialBlob;
   public uint Persist,AttributeCount;public IntPtr Attributes,TargetAlias,UserName;
  }
  [DllImport("advapi32.dll",EntryPoint="CredReadW",CharSet=CharSet.Unicode,SetLastError=true)]
  static extern bool CredRead(string target,uint type,uint flags,out IntPtr credential);
  [DllImport("advapi32.dll",EntryPoint="CredWriteW",SetLastError=true)]
  static extern bool CredWrite(ref CREDENTIAL credential,uint flags);
  [DllImport("advapi32.dll",EntryPoint="CredDeleteW",CharSet=CharSet.Unicode,SetLastError=true)]
  static extern bool CredDelete(string target,uint type,uint flags);
  [DllImport("advapi32.dll")] static extern void CredFree(IntPtr p);
  sealed class State {public string Epoch;public Association Peer;}
  public CredentialTrustStore(bool steam=false):this(steam?"JARVIS/steam/browser-association/v1":"JARVIS/browser-association/v1",false){}
  internal CredentialTrustStore(string name,bool fixture){
   if(fixture?!FixtureName.IsMatch(name??""):name!="JARVIS/browser-association/v1"&&name!="JARVIS/steam/browser-association/v1")throw new TrustUnavailable();
   target=name;
   using(var identity=WindowsIdentity.GetCurrent())user=identity.User;
   system=new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null);
   if(user==null||user.Equals(system))throw new TrustUnavailable();
   using(var sha=SHA256.Create())mutexName="Global\\JarvisBrowserTrust-"+BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(user.Value+"|"+target))).Replace("-","");
  }
  sealed class Lease:IDisposable {
   public Mutex Gate;public bool Held;
   public void Dispose(){if(Gate==null)return;try{if(Held)Gate.ReleaseMutex();}finally{Gate.Dispose();}}
  }
  Lease Lock(){
   var acl=new MutexSecurity();acl.SetAccessRuleProtection(true,false);acl.SetOwner(user);
   foreach(var sid in new[]{user,system})acl.AddAccessRule(new MutexAccessRule(sid,MutexRights.FullControl,AccessControlType.Allow));
   var l=new Lease();bool created;
   try{
    l.Gate=new Mutex(false,mutexName,out created,acl);
    var actual=l.Gate.GetAccessControl();
    if(!user.Equals((SecurityIdentifier)actual.GetOwner(typeof(SecurityIdentifier)))||!actual.AreAccessRulesProtected)throw new TrustUnavailable();
    foreach(MutexAccessRule rule in actual.GetAccessRules(true,true,typeof(SecurityIdentifier))){
      var sid=(SecurityIdentifier)rule.IdentityReference;
      if(rule.AccessControlType!=AccessControlType.Allow||(!sid.Equals(user)&&!sid.Equals(system)))throw new TrustUnavailable();
    }
    try{l.Held=l.Gate.WaitOne(1000);}
    catch(AbandonedMutexException){l.Held=true;throw new TrustUnavailable();}
    if(!l.Held)throw new TrustUnavailable();return l;
   }catch{l.Dispose();throw;}
  }
  static bool Same(byte[] a,byte[] b){if(a==null||b==null||a.Length!=b.Length)return false;int v=0;for(int i=0;i<a.Length;i++)v|=a[i]^b[i];return v==0;}
  static string Text(byte[] raw,int start,int n){for(int i=start;i<start+n;i++)if(raw[i]>127)throw new TrustUnavailable();return Encoding.ASCII.GetString(raw,start,n);}
  static byte[] Encode(State state){
   if(state==null||!Fmt.Epoch.IsMatch(state.Epoch??""))throw new TrustUnavailable();
   bool active=state.Peer!=null;var raw=new byte[active?ActiveSize:TombstoneSize];Magic.CopyTo(raw,0);raw[4]=(byte)(active?1:0);
   Encoding.ASCII.GetBytes(state.Epoch).CopyTo(raw,5);
   if(active){
    var a=state.Peer;if(a.Epoch!=state.Epoch)throw new TrustUnavailable();
    Encoding.ASCII.GetBytes(a.Profile).CopyTo(raw,69);Encoding.ASCII.GetBytes(a.Extension).CopyTo(raw,101);
    var key=a.CopyKey();try{key.CopyTo(raw,133);}finally{Array.Clear(key,0,key.Length);}
   }
   return raw;
  }
  static State Decode(byte[] raw){
   if(raw==null||raw.Length<TombstoneSize||!Same(raw.Take(4).ToArray(),Magic))throw new TrustUnavailable();
   string epoch=Text(raw,5,64);if(!Fmt.Epoch.IsMatch(epoch))throw new TrustUnavailable();
   if(raw[4]==0&&raw.Length==TombstoneSize)return new State{Epoch=epoch};
   if(raw[4]!=1||raw.Length!=ActiveSize)throw new TrustUnavailable();
   byte[] key=new byte[32];Buffer.BlockCopy(raw,133,key,0,32);
   try{return new State{Epoch=epoch,Peer=new Association(Text(raw,69,32),Text(raw,101,32),epoch,key)};}
   finally{Array.Clear(key,0,key.Length);}
  }
  byte[] ReadCipher(){
   IntPtr p;
   if(!CredRead(target,Generic,0,out p)){if(Marshal.GetLastWin32Error()==Missing)return null;throw new TrustUnavailable();}
   try{
    if(p==IntPtr.Zero)throw new TrustUnavailable();
    var c=(CREDENTIAL)Marshal.PtrToStructure(p,typeof(CREDENTIAL));
    if(c.Type!=Generic||c.Persist!=PersistLocalMachine||c.AttributeCount!=0||
       Marshal.PtrToStringUni(c.TargetName)!=target||c.CredentialBlob==IntPtr.Zero||c.CredentialBlobSize<1||c.CredentialBlobSize>MaxCipher)throw new TrustUnavailable();
    var raw=new byte[(int)c.CredentialBlobSize];Marshal.Copy(c.CredentialBlob,raw,0,raw.Length);return raw;
   }finally{if(p!=IntPtr.Zero)CredFree(p);}
  }
  void WriteCipher(byte[] data){
   if(data==null||data.Length<1||data.Length>MaxCipher)throw new TrustUnavailable();
   var c=new CREDENTIAL{Type=Generic,Persist=PersistLocalMachine,CredentialBlobSize=(uint)data.Length};
   try{
    c.TargetName=Marshal.StringToHGlobalUni(target);
    c.UserName=Marshal.StringToHGlobalUni("JARVIS Browser Association");
    c.CredentialBlob=Marshal.AllocHGlobal(data.Length);Marshal.Copy(data,0,c.CredentialBlob,data.Length);
    if(!CredWrite(ref c,0))throw new TrustUnavailable();
   }finally{
    if(c.CredentialBlob!=IntPtr.Zero){for(int i=0;i<data.Length;i++)Marshal.WriteByte(c.CredentialBlob,i,0);Marshal.FreeHGlobal(c.CredentialBlob);}
    if(c.TargetName!=IntPtr.Zero)Marshal.FreeHGlobal(c.TargetName);
    if(c.UserName!=IntPtr.Zero)Marshal.FreeHGlobal(c.UserName);
   }
  }
  State ReadLocked(){
   byte[] enc=ReadCipher();if(enc==null)return null;byte[] raw=null;
   try{raw=ProtectedData.Unprotect(enc,Entropy,DataProtectionScope.CurrentUser);return Decode(raw);}
   finally{Array.Clear(enc,0,enc.Length);if(raw!=null)Array.Clear(raw,0,raw.Length);}
  }
  void SaveLocked(State state){
   byte[] raw=Encode(state),enc=null;
   try{
    enc=ProtectedData.Protect(raw,Entropy,DataProtectionScope.CurrentUser);WriteCipher(enc);
    State after=ReadLocked();
    if(after==null||after.Epoch!=state.Epoch||(after.Peer==null)!=(state.Peer==null))throw new TrustUnavailable();
    if(state.Peer!=null){
     var a=state.Peer.CopyKey();var b=after.Peer.CopyKey();
     try{if(state.Peer.Profile!=after.Peer.Profile||state.Peer.Extension!=after.Peer.Extension||!Same(a,b))throw new TrustUnavailable();}
     finally{Array.Clear(a,0,a.Length);Array.Clear(b,0,b.Length);}
    }
   }finally{Array.Clear(raw,0,raw.Length);if(enc!=null)Array.Clear(enc,0,enc.Length);}
  }
  internal sealed class Snapshot {internal string Epoch;internal Association Peer;}
  internal Snapshot ReadSnapshot(){try{using(var l=Lock()){var s=ReadLocked();return s==null?new Snapshot():new Snapshot{Epoch=s.Epoch,Peer=s.Peer};}}catch{throw new TrustUnavailable();}}
  public Association Read(){return ReadSnapshot().Peer;}
  public string Epoch(){try{using(var l=Lock()){var s=ReadLocked();return s==null?null:s.Epoch;}}catch{throw new TrustUnavailable();}}
  public bool Install(Association next,string expectedEpoch,bool explicitApproval){
   if(!explicitApproval||next==null)return false;
   try{using(var l=Lock()){
    var current=ReadLocked();
    if((current==null?null:current.Epoch)!=expectedEpoch||next.Epoch==expectedEpoch)return false;
    if(current!=null&&current.Peer!=null){
      var a=current.Peer.CopyKey();var b=next.CopyKey();
      try{if(Same(a,b))return false;}finally{Array.Clear(a,0,a.Length);Array.Clear(b,0,b.Length);}
    }
    SaveLocked(new State{Epoch=next.Epoch,Peer=next});return true;
   }}catch{throw new TrustUnavailable();}
  }
  public bool Revoke(string expectedEpoch,bool explicitApproval){
   if(!explicitApproval||!Fmt.Epoch.IsMatch(expectedEpoch??""))return false;
   try{using(var l=Lock()){
    State s=ReadLocked();if(s==null||s.Peer==null||s.Epoch!=expectedEpoch)return false;
    SaveLocked(new State{Epoch=Fmt.FreshEpoch(),Peer=null});return true;
   }}catch{throw new TrustUnavailable();}
  }
  // Fixture-only helpers: exact random test target, not available for real target.
  internal byte[] ReadFixtureCipher(){if(!FixtureName.IsMatch(target))throw new TrustUnavailable();using(var l=Lock())return ReadCipher();}
  internal void WriteFixtureCipher(byte[] raw){if(!FixtureName.IsMatch(target))throw new TrustUnavailable();using(var l=Lock())WriteCipher(raw);}
  internal bool RemoveFixture(){
   if(!FixtureName.IsMatch(target))throw new TrustUnavailable();
   using(var l=Lock()){if(!CredDelete(target,Generic,0)&&Marshal.GetLastWin32Error()!=Missing)return false;return ReadCipher()==null;}
  }
 }
}

