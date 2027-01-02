using System;
using System.Linq;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Automation;

class ExtensionSetup {
 [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
 [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
 [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint threadId);
 [DllImport("user32.dll",SetLastError=true)] static extern IntPtr OpenInputDesktop(uint flags,bool inherit,uint access);
 [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
 [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
 static extern bool GetUserObjectInformation(IntPtr handle,int index,StringBuilder value,int length,out int needed);
 [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h,uint c);
 [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h,out uint p);
 [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h,StringBuilder s,int n);
 delegate bool EnumProc(IntPtr h,IntPtr p);
 [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f,IntPtr p);
 static string exe,manager,folder;
 static IntPtr browser;
 static uint browserPid;
 static string tabToken;
 static string stage="manager";
 static string proofReason="browser_window_unknown";
 static bool mutation=false;
 static readonly Stopwatch clock=Stopwatch.StartNew();
 static int Budget=33000;
 static string Label(AutomationElement e){return (e.Current.Name??"").Trim();}
 static bool IsLabel(AutomationElement e,params string[] allowed){return allowed.Any(n=>String.Equals(n,Label(e),StringComparison.OrdinalIgnoreCase));}
 static string Token(AutomationElement e){if(e==null)return null;var r=e.GetRuntimeId();return r==null||r.Length==0?null:String.Join(".",r.Select(x=>x.ToString()));}
 static bool Same(AutomationElement a,AutomationElement b){return a!=null&&b!=null&&Automation.Compare(a,b);}
 static bool Visible(AutomationElement e){return e!=null&&!e.Current.IsOffscreen&&e.Current.IsEnabled;}
 static bool WithinBudget(){return clock.ElapsedMilliseconds<Budget;}
 static string DesktopName(IntPtr h){
  if(h==IntPtr.Zero)return null;var b=new StringBuilder(256);int bytes;
  return GetUserObjectInformation(h,2,b,b.Capacity*2,out bytes)?b.ToString():null;
 }
 static bool OnInputDesktop(){
  // Read-only admission. Do not switch desktops, open windows, or print names.
  IntPtr input=OpenInputDesktop(0,false,1);
  if(input==IntPtr.Zero)return false;
  try{
   string own=DesktopName(GetThreadDesktop(GetCurrentThreadId())),actual=DesktopName(input);
   return !String.IsNullOrEmpty(own)&&!String.IsNullOrEmpty(actual)&&own==actual;
  }finally{CloseDesktop(input);}
 }
 static string Class(IntPtr h){var b=new StringBuilder(256);return GetClassName(h,b,b.Capacity)>0?b.ToString():"";}
 static uint Pid(IntPtr h){uint p;GetWindowThreadProcessId(h,out p);return p;}
 static bool SameExe(IntPtr h){
  try{uint p=Pid(h);return p>0&&String.Equals(Path.GetFullPath(Process.GetProcessById((int)p).MainModule.FileName),exe,StringComparison.OrdinalIgnoreCase);}
  catch{return false;}
 }
 static bool Chrome(AutomationElement root,AutomationElement e){
  for(int i=0;i<64&&e!=null;i++,e=TreeWalker.RawViewWalker.GetParent(e)){
   if(Same(root,e))return true;
   if(e.Current.ControlType==ControlType.Document)return false;
  }return false;
 }
 static string Selected(AutomationElement root){
  var all=root.FindAll(TreeScope.Descendants,new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.TabItem));
  if(all.Count>512)return null;
  var a=all.Cast<AutomationElement>().Where(e=>{object p;return Chrome(root,e)&&e.TryGetCurrentPattern(SelectionItemPattern.Pattern,out p)&&((SelectionItemPattern)p).Current.IsSelected;}).ToArray();
  return a.Length==1?Token(a[0]):null;
 }
 static AutomationElement Doc(bool requireForeground=true){
  proofReason="browser_window_unknown";
  if(!WithinBudget()||browser==IntPtr.Zero||!IsWindowVisible(browser)||Class(browser)!="Chrome_WidgetWin_1"||Pid(browser)!=browserPid||!SameExe(browser))return null;
  if(requireForeground&&GetForegroundWindow()!=browser){proofReason="foreground_not_manager";return null;}
  var root=AutomationElement.FromHandle(browser);
  string tok=Selected(root);if(String.IsNullOrEmpty(tok)||tok!=tabToken){proofReason="selected_tab_unavailable";return null;}
  var all=root.FindAll(TreeScope.Descendants,new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Document),new PropertyCondition(AutomationElement.IsOffscreenProperty,false)));
  if(all.Count>256){proofReason="multiple_active_docs";return null;}
  var docs=all.Cast<AutomationElement>().Where(d=>Chrome(root,TreeWalker.RawViewWalker.GetParent(d))).ToArray();
  if(docs.Length>1){proofReason="multiple_active_docs";return null;}
  object p;if(docs.Length!=1||!docs[0].TryGetCurrentPattern(ValuePattern.Pattern,out p)){proofReason="document_unavailable";return null;}
  var val=((ValuePattern)p).Current.Value;
  if(val!=manager&&val!=manager+"/"){proofReason="foreground_not_manager";return null;}
  if((requireForeground&&GetForegroundWindow()!=browser)||Pid(browser)!=browserPid||Selected(root)!=tabToken){proofReason="selected_tab_unavailable";return null;}
  proofReason="manager_confirmed";return docs[0];
 }
 static AutomationElement[] Named(AutomationElement root, params string[] labels){
  var cond=new OrCondition(labels.Select(n=>(Condition)new PropertyCondition(AutomationElement.NameProperty,n,PropertyConditionFlags.IgnoreCase)).ToArray());
  var all=root.FindAll(TreeScope.Descendants,cond);if(all.Count>64)throw new InvalidOperationException();
  return all.Cast<AutomationElement>().Where(Visible).ToArray();
 }
 static AutomationElement Unique(AutomationElement root,ControlType type,params string[] labels){
  var a=Named(root,labels).Where(x=>x.Current.ControlType==type).ToArray();
  return a.Length==1?a[0]:null;
 }
 static bool StillManager(AutomationElement original,AutomationElement e,ControlType type,params string[] labels){
  var doc=Doc();return Same(original,doc)&&Same(e,Unique(doc,type,labels));
 }
 static readonly string[] Dev={"Developer mode","\u0420\u0435\u0436\u0438\u043c \u0440\u0430\u0437\u0440\u0430\u0431\u043e\u0442\u0447\u0438\u043a\u0430"};
 static readonly string[] Load={"Load unpacked","\u0417\u0430\u0433\u0440\u0443\u0437\u0438\u0442\u044c \u0440\u0430\u0441\u043f\u0430\u043a\u043e\u0432\u0430\u043d\u043d\u043e\u0435 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435","\u0417\u0430\u0433\u0440\u0443\u0437\u0438\u0442\u044c \u0440\u0430\u0441\u043f\u0430\u043a\u043e\u0432\u0430\u043d\u043d\u043e\u0435"};
 static readonly string[] Extension={"JARVIS \u2022 \u0411\u0440\u0430\u0443\u0437\u0435\u0440","JARVIS \u2022 \u0411\u0440\u0430\u0443\u0437\u0435\u0440 "};
 static readonly string[] Folder={"Folder:","Folder","\u041f\u0430\u043f\u043a\u0430:","\u041f\u0430\u043f\u043a\u0430"};
 static readonly string[] Select={"Select Folder","\u0412\u044b\u0431\u0440\u0430\u0442\u044c \u043f\u0430\u043f\u043a\u0443","\u0412\u044b\u0431\u043e\u0440 \u043f\u0430\u043f\u043a\u0438"};
 static AutomationElement DevToggle(AutomationElement d){
  var a=Named(d,Dev).Where(e=>{object p;return e.TryGetCurrentPattern(TogglePattern.Pattern,out p);}).ToArray();
  return a.Length==1?a[0]:null;
 }
 static bool StillDev(AutomationElement d,AutomationElement e){var now=Doc();return Same(d,now)&&Same(e,DevToggle(now));}
 static bool ExistingCard(AutomationElement d){
  var all=d.FindAll(TreeScope.Descendants,new OrCondition(Extension.Select(n=>(Condition)new PropertyCondition(AutomationElement.NameProperty,n,PropertyConditionFlags.IgnoreCase)).ToArray()));
  return all.Count>0;
 }
 static IntPtr[] OwnedDialogs(){
  var found=new List<IntPtr>();
  EnumWindows((h,p)=>{if(IsWindowVisible(h)&&Class(h)=="#32770"&&Pid(h)==browserPid&&GetWindow(h,4)==browser)found.Add(h);return true;},IntPtr.Zero);
  return found.ToArray();
 }
 static AutomationElement Dialog(IntPtr h){
  if(!WithinBudget()||h==IntPtr.Zero||GetForegroundWindow()!=h||Class(h)!="#32770"||Pid(h)!=browserPid||GetWindow(h,4)!=browser||!SameExe(browser))return null;
  if(OwnedDialogs().Length!=1||Doc(false)==null||GetForegroundWindow()!=h)return null;
  return AutomationElement.FromHandle(h);
 }
 // Bound to the exact bundled manifest and hash set below. If the shipped
 // manifest version changes, rebind this constant together with those hashes.
 const string PinnedExtensionVersion="1.0.23";
 static string localFolder;
 static bool PlainDirectory(string path){
  try{
   if(!Path.IsPathRooted(path)||!String.Equals(path,Path.GetFullPath(path),StringComparison.OrdinalIgnoreCase)||!Directory.Exists(path))return false;
   for(var d=new DirectoryInfo(path);d!=null;d=d.Parent){
    if((d.Attributes&FileAttributes.ReparsePoint)!=0)return false;
   }
   return true;
  }catch{return false;}
 }
 static bool CanonicalFolderAllowed(string input,string local){
  try{
   if(String.IsNullOrEmpty(input)||String.IsNullOrEmpty(local)||!Path.IsPathRooted(input)||!PlainDirectory(local))return false;
   string exact=Path.GetFullPath(input);
   if(!String.Equals(input,exact,StringComparison.OrdinalIgnoreCase))return false;
   string stable=Path.Combine(local,"JARVISBrowserExtension"),fresh=Path.Combine(local,"JARVISBrowserExtension-"+PinnedExtensionVersion);
   string reused15=Path.Combine(local,"JARVISBrowserExtension-1.0.15"),reused16=Path.Combine(local,"JARVISBrowserExtension-1.0.16"),reused17=Path.Combine(local,"JARVISBrowserExtension-1.0.17"),reused18=Path.Combine(local,"JARVISBrowserExtension-1.0.18"),reused19=Path.Combine(local,"JARVISBrowserExtension-1.0.19"),reused20=Path.Combine(local,"JARVISBrowserExtension-1.0.20"),reused21=Path.Combine(local,"JARVISBrowserExtension-1.0.21"),reused22=Path.Combine(local,"JARVISBrowserExtension-1.0.22");
   // Same exact extension ID; historical folder names only. Leaf proof is .23.
   return String.Equals(exact,stable,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,fresh,StringComparison.OrdinalIgnoreCase)||
          (PinnedExtensionVersion=="1.0.23"&&(String.Equals(exact,reused15,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,reused16,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,reused17,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,reused18,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,reused19,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,reused20,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,reused21,StringComparison.OrdinalIgnoreCase)||String.Equals(exact,reused22,StringComparison.OrdinalIgnoreCase)));
  }catch{return false;}
 } static bool FolderStillValid(){
  try{
   string[] names={"manifest.json","native_association.js","player.js","popup.css","popup.html","popup.js","worker.js","worker_core.js"};
   string[] hashes={"71377f437f9e9e27377cd44516c62d178f071a56277cf95ea39e06b72ea71172","ecee49972b242d1e349bd87156d89d0d1cad40f340aaaaf8ddfdd0ddfd72d6ac","4f5d6f8f4b15b51930f7f863b41be7b9086855009dd4137a15be2056d38fbb69","5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef","f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31","ec7a2fce00f17db6ec4c76f6f4b60a988352ee8f8812e7e3487ce255e555e545","16cc03c085692b5359c4a983b65e6ffb728cc3829394b6ebd5e47620132a2c71","88734a0e677d166578b2794670f2513fa16a4e4aaf8f351673d1eefe605229dd"};
   if(!CanonicalFolderAllowed(folder,localFolder)||!PlainDirectory(folder))return false;
   if(!Directory.GetFileSystemEntries(folder).Select(Path.GetFileName).OrderBy(x=>x,StringComparer.Ordinal).SequenceEqual(names.OrderBy(x=>x,StringComparer.Ordinal)))return false;
   using(var h=SHA256.Create())for(int i=0;i<names.Length;i++){
    var f=Path.Combine(folder,names[i]);if((File.GetAttributes(f)&(FileAttributes.ReparsePoint|FileAttributes.Directory))!=0)return false;
    using(var stream=File.OpenRead(f)){if(BitConverter.ToString(h.ComputeHash(stream)).Replace("-","").ToLowerInvariant()!=hashes[i])return false;}
   }
   return true;
  }catch{return false;}
 }
 static void Wait(){Thread.Sleep(200);}
 static string Run(bool probe){
  AutomationElement d=null;
  // Read-only startup grace; not a mutation retry. Never choose among windows.
  while(clock.ElapsedMilliseconds<8000){
   IntPtr fg=GetForegroundWindow();
   // An actual foreground exact browser and manager document settle window
   // identity, even if other windows of the same signed browser exist.
   if(fg!=IntPtr.Zero&&Class(fg)=="Chrome_WidgetWin_1"&&IsWindowVisible(fg)&&SameExe(fg)){
    browser=fg;browserPid=Pid(browser);
    tabToken=Selected(AutomationElement.FromHandle(browser));d=Doc();
    if(d!=null)break;
   }else if(fg==IntPtr.Zero)proofReason="browser_window_unknown";
   else if(Class(fg)!="Chrome_WidgetWin_1"||!IsWindowVisible(fg))proofReason="foreground_not_browser";
   else proofReason="foreground_browser_mismatch";
   Wait();
  }
  if(d==null)return (probe?"probe:":"manual_required:")+proofReason;
  var dev=DevToggle(d);
  if(probe){
   if(dev==null)return "probe:developer_missing";
   object pr;if(!dev.TryGetCurrentPattern(TogglePattern.Pattern,out pr))return "probe:developer_missing";
   var state=((TogglePattern)pr).Current.ToggleState;
   if(state==ToggleState.Off)return "probe:developer_off";
   if(state!=ToggleState.On)return "probe:developer_unknown";
   return Unique(d,ControlType.Button,Load)==null?"probe:developer_on_load_missing":"probe:developer_on_load_present";
  }
  if(ExistingCard(d))return "manual_required:duplicate";
  if(dev==null||!StillDev(d,dev))return "manual_required:enable_dev_mode";
  stage="enable_dev_mode";object raw;
  if(!dev.TryGetCurrentPattern(TogglePattern.Pattern,out raw))return "manual_required:enable_dev_mode";
  var toggle=(TogglePattern)raw;
  if(toggle.Current.ToggleState==ToggleState.Off){
   mutation=true;toggle.Toggle();
   // No second toggle, even if the provider throws or the state is unclear.
   bool on=false;
   while(WithinBudget()){
    d=Doc();if(d==null)return "manual_required:enable_dev_mode";
    var actual=DevToggle(d);
    if(actual==null||!Same(actual,dev)||!actual.TryGetCurrentPattern(TogglePattern.Pattern,out raw))return "manual_required:enable_dev_mode";
    if(((TogglePattern)raw).Current.ToggleState==ToggleState.On){on=true;break;}Wait();
   }if(!on)return "timeout:enable_dev_mode";
  }else if(toggle.Current.ToggleState!=ToggleState.On)return "manual_required:enable_dev_mode";
  stage="load_unpacked";
  d=Doc();if(d==null||ExistingCard(d))return "manual_required:load_unpacked";
  var load=Unique(d,ControlType.Button,Load);
  if(load==null||OwnedDialogs().Length!=0||!StillManager(d,load,ControlType.Button,Load)||!load.TryGetCurrentPattern(InvokePattern.Pattern,out raw))return "manual_required:load_unpacked";
  mutation=true;((InvokePattern)raw).Invoke();
  stage="folder";
  IntPtr dialog=IntPtr.Zero;
  AutomationElement chooser=null;
  while(WithinBudget()){
   dialog=GetForegroundWindow();chooser=Dialog(dialog);if(chooser!=null)break;
   if(dialog!=browser)return "manual_required:folder";
   Wait();
  }
  if(chooser==null)return "timeout:folder";
  var edit=Unique(chooser,ControlType.Edit,Folder);
  var select=Unique(chooser,ControlType.Button,Select);
  if(edit==null||select==null||!edit.TryGetCurrentPattern(ValuePattern.Pattern,out raw))return "manual_required:folder";
  var value=(ValuePattern)raw;if(value.Current.IsReadOnly||!FolderStillValid())return "manual_required:folder";
  var now=Dialog(dialog);
  if(!Same(now,chooser)||!Same(edit,Unique(now,ControlType.Edit,Folder))||!Same(select,Unique(now,ControlType.Button,Select)))return "manual_required:folder";
  mutation=true;value.SetValue(folder);
  stage="selection";
  now=Dialog(dialog);
  if(!Same(now,chooser)||!Same(edit,Unique(now,ControlType.Edit,Folder))||!Same(select,Unique(now,ControlType.Button,Select))||!edit.TryGetCurrentPattern(ValuePattern.Pattern,out raw)||((ValuePattern)raw).Current.Value!=folder||!FolderStillValid())return "manual_required:selection";
  if(!select.TryGetCurrentPattern(InvokePattern.Pattern,out raw))return "manual_required:selection";
  mutation=true;((InvokePattern)raw).Invoke();
  stage="verification";
  while(WithinBudget()){
   if(GetForegroundWindow()==dialog){Wait();continue;}
   if(GetForegroundWindow()!=browser)return "manual_required:verification";
   d=Doc();
   if(d!=null&&ExistingCard(d)){
    // A matching visible name alone does not prove identity/permissions.
    // Report permission/manual confirmation, never a proven install.
    return "manual_required:verification";
   }
   Wait();
  }
  return "timeout:verification";
 }
 [STAThread] static int Main(string[] a){
  Console.OutputEncoding=new UTF8Encoding(false);
  try{
   if(a.Length!=4||!(a[0]=="--consent-enable-and-load"||a[0]=="--probe"))return 2;
   exe=Path.GetFullPath(a[1]);manager=a[2];folder=Path.GetFullPath(a[3]);
   string n=Path.GetFileName(exe).ToLowerInvariant();
   if(!((n=="msedge.exe"&&manager=="edge://extensions")||(n=="chrome.exe"&&manager=="chrome://extensions")))return 2;
   localFolder=Path.GetFullPath(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData));
   if(!CanonicalFolderAllowed(a[3],localFolder))return 2;
   // The alternate folder must already contain the exact pinned package even
   // for probe; no permission to probe arbitrary or partly prepared paths.
   if(!String.Equals(folder,Path.Combine(localFolder,"JARVISBrowserExtension"),StringComparison.OrdinalIgnoreCase)&&!FolderStillValid())return 2;
   if(!OnInputDesktop()){
    Console.WriteLine(a[0]=="--probe"?"probe:desktop_unavailable":"manual_required:desktop_unavailable");return 0;
   }
   if(a[0]!="--probe"&&!FolderStillValid())return 2;
   Console.WriteLine(Run(a[0]=="--probe"));return 0;
  }catch{Console.WriteLine(a.Length>0&&a[0]=="--probe"?"probe:provider_unavailable":"manual_required:"+(mutation?"unknown":stage));return 0;}
 }
}
