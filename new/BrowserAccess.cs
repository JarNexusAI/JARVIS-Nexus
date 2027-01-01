using System;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Automation;
using System.Runtime.InteropServices;
class BrowserAccess {
 [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
 static string Name(AutomationElement e){return e.Current.Name??"";}
 static bool Match(string s,string pattern){return Regex.IsMatch(s,pattern,RegexOptions.IgnoreCase);}
 static bool IsBrowserChrome(AutomationElement root, AutomationElement e){
  for(int i=0;i<64&&e!=null;i++){
   if(Automation.Compare(root,e))return true;
   if(e.Current.ControlType==ControlType.Document)return false;
   e=TreeWalker.RawViewWalker.GetParent(e);
  }
  return false;
 }
 static AutomationElement[] BrowserTabs(AutomationElement root){
  var all=root.FindAll(TreeScope.Descendants,new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.TabItem));
  return all.Cast<AutomationElement>().Where(e=>{
   object pat;
   return IsBrowserChrome(root,e)&&e.TryGetCurrentPattern(SelectionItemPattern.Pattern,out pat);
  }).ToArray();
 }
 static string ElementToken(AutomationElement e){
  var id=e.GetRuntimeId();
  return id!=null&&id.Length>0?String.Join(".",id.Select(x=>x.ToString(System.Globalization.CultureInfo.InvariantCulture))):null;
 }
 static string TabTable(AutomationElement[] tabs){
  if(tabs.Length==0||tabs.Length>512)throw new InvalidOperationException();
  var seen=new System.Collections.Generic.HashSet<string>();
  var lines=new StringBuilder();
  foreach(var e in tabs){
   var token=ElementToken(e);
   string name=Name(e);
   if(String.IsNullOrEmpty(token)||token.Length>4096||!seen.Add(token)||name.Length>4096)throw new InvalidOperationException();
   if(lines.Length!=0)lines.Append('\n');
   lines.Append(token).Append(':').Append(Convert.ToBase64String(Encoding.UTF8.GetBytes(name)));
  }
  return lines.ToString();
 }
 static string TableDigest(AutomationElement[] tabs){
  using(var h=System.Security.Cryptography.SHA256.Create())
   return BitConverter.ToString(h.ComputeHash(Encoding.ASCII.GetBytes(TabTable(tabs)))).Replace("-","").ToLowerInvariant();
 }
 static string SelectedToken(AutomationElement root){
  var active=BrowserTabs(root).Where(e=>{
   object pat;
   return e.TryGetCurrentPattern(SelectionItemPattern.Pattern,out pat)&&((SelectionItemPattern)pat).Current.IsSelected;
  }).ToArray();
  return active.Length==1?ElementToken(active[0]):null;
 }
 static bool TargetValid(IntPtr hwnd,string token){
  return !String.IsNullOrEmpty(token)&&GetForegroundWindow()==hwnd
   && SelectedToken(AutomationElement.FromHandle(hwnd))==token;
 }
 static string DocumentUrl(AutomationElement doc){
  object pat;
  return doc!=null&&!doc.Current.IsOffscreen&&doc.TryGetCurrentPattern(ValuePattern.Pattern,out pat)
    ?((ValuePattern)pat).Current.Value:"";
 }
 // Select only a unique visible top-level document. Nested player frames and
 // hidden documents from old tabs/sidebar content are never the active page.
 static AutomationElement ActiveDocument(AutomationElement root){
  var filter=new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Document),new PropertyCondition(AutomationElement.IsOffscreenProperty,false));
  var docs=root.FindAll(TreeScope.Descendants,filter);
  if(docs.Count>256)return null;
  var top=docs.Cast<AutomationElement>().Where(d=>IsBrowserChrome(root,TreeWalker.RawViewWalker.GetParent(d))).ToArray();
  return top.Length==1?top[0]:null;
 }
 static bool AddressIdentity(AutomationElement e){
  if(e==null)return false;
  string name=(Name(e)??"").Trim();string id=e.Current.AutomationId??"";
  return Match(name,@"^(address and search bar|address bar|search or enter (?:web )?address|enter (?:search or )?web address|search or enter url|адресная строка(?: и (?:строка поиска|панель поиска|поиск))?|поле адреса и поиска|поиск или ввод (?:веб-)?адреса|введите (?:веб-)?адрес или поисковый запрос)$")||
   Match(id,@"^(addressEditBox|urlbar-input|omnibox|omnibox-input|location-bar|address-bar)$");
 }
 static bool ExactAddressEdit(AutomationElement root,AutomationElement e){
  if(e==null||!IsBrowserChrome(root,e)||!e.Current.IsEnabled||e.Current.IsOffscreen)return false;
  var type=e.Current.ControlType;
  if(type!=ControlType.Edit&&type!=ControlType.ComboBox)return false;
  if(!e.Current.IsKeyboardFocusable&&!e.Current.HasKeyboardFocus)return false;
  // Allow the actual edit inside a clearly identified browser-chrome address
  // ComboBox/Edit, through bounded wrapper ancestry. Never cross a Document.
  var owner=e;
  for(int i=0;i<5&&owner!=null;i++){
   if(!IsBrowserChrome(root,owner))return false;
   var ot=owner.Current.ControlType;
   if((ot==ControlType.Edit||ot==ControlType.ComboBox)&&AddressIdentity(owner))return true;
   if(Automation.Compare(root,owner))break;
   owner=TreeWalker.RawViewWalker.GetParent(owner);
  }
  return false;
 }
 static bool AddressDocumentValid(IntPtr hwnd,AutomationElement root,string token,string previous){
  if(!TargetValid(hwnd,token))return false;
  var doc=ActiveDocument(root);
  object raw;
  // Missing/ambiguous Document or unavailable ValuePattern is unknown, not
  // proof of an empty address. An observed empty value is distinct.
  if(doc==null||doc.Current.IsOffscreen||!doc.TryGetCurrentPattern(ValuePattern.Pattern,out raw))return false;
  string actual=((ValuePattern)raw).Current.Value;
  return actual!=null&&actual==previous&&TargetValid(hwnd,token);
 }
 static bool AddressAncestor(AutomationElement parent,AutomationElement child){
  for(int i=0;i<5&&child!=null;i++){
   if(Automation.Compare(parent,child))return true;
   if(child.Current.ControlType==ControlType.Document)return false;
   child=TreeWalker.RawViewWalker.GetParent(child);
  }
  return false;
 }
 static string AddressFocusProof(IntPtr hwnd,AutomationElement root,string tabToken,string addressToken,string previous,
                                 out AutomationElement e,out ValuePattern value){
  e=null;value=null;
  if(!AddressDocumentValid(hwnd,root,tabToken,previous))return "target";
  e=AutomationElement.FocusedElement;
  if(!ExactAddressEdit(root,e)||ElementToken(e)!=addressToken)return "identity";
  if(!e.Current.HasKeyboardFocus)return "focus";
  object raw;
  if(!e.TryGetCurrentPattern(ValuePattern.Pattern,out raw))return "pattern";
  value=(ValuePattern)raw;
  if(!AddressDocumentValid(hwnd,root,tabToken,previous))return "target";
  var now=AutomationElement.FocusedElement;
  return now!=null&&Automation.Compare(now,e)&&now.Current.HasKeyboardFocus?"ok":"focus";
 }
 static bool SafeAddress(string raw){
  if(String.IsNullOrEmpty(raw)||raw.Length>8192||raw.Any(Char.IsControl))return false;
  if(raw=="about:blank")return true;
  Uri uri;
  return Uri.TryCreate(raw,UriKind.Absolute,out uri)&&(uri.Scheme=="http"||uri.Scheme=="https")
    && !String.IsNullOrEmpty(uri.Host)&&String.IsNullOrEmpty(uri.UserInfo);
 }
 static string SetAddress(IntPtr hwnd,AutomationElement root,string tabToken,string previous,string requested){
  bool attempted=false;
  try{
   if(!SafeAddress(requested))return "invalid";
   if(!AddressDocumentValid(hwnd,root,tabToken,previous))return "target";
   var e=AutomationElement.FocusedElement;
   if(!ExactAddressEdit(root,e)||!e.Current.HasKeyboardFocus){
    var filter=new OrCondition(new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Edit),
                               new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.ComboBox));
    var all=root.FindAll(TreeScope.Descendants,filter);
    if(all.Count>512)return "identity";
    var hits=all.Cast<AutomationElement>().Where(x=>ExactAddressEdit(root,x)).ToArray();
    if(hits.Length==1)e=hits[0];
    else{
     var edits=hits.Where(x=>x.Current.ControlType==ControlType.Edit).ToArray();
     if(edits.Length!=1||!hits.All(x=>AddressAncestor(x,edits[0])))return "identity";
     e=edits[0];
    }
    if(!AddressDocumentValid(hwnd,root,tabToken,previous)||!ExactAddressEdit(root,e))return "target";
    e.SetFocus();
    var actual=AutomationElement.FocusedElement;
    if(!ExactAddressEdit(root,actual)||!AddressAncestor(e,actual))return "focus";
    e=actual;
   }
   string addressToken=ElementToken(e);
   if(String.IsNullOrEmpty(addressToken))return "identity";
   AutomationElement focused;ValuePattern value;
   string status=AddressFocusProof(hwnd,root,tabToken,addressToken,previous,out focused,out value);
   if(status!="ok")return status;
   if(value.Current.IsReadOnly)return "keyboard:"+addressToken;
   // No fallback is permitted after attempting SetValue, even if it throws.
   attempted=true;
   value.SetValue(requested);
   status=AddressFocusProof(hwnd,root,tabToken,addressToken,previous,out focused,out value);
   if(status!="ok")return "unknown";
   if(value.Current.Value!=requested)return "unknown";
   status=AddressFocusProof(hwnd,root,tabToken,addressToken,previous,out focused,out value);
   return status=="ok"&&value.Current.Value==requested?"set:"+addressToken:"unknown";
  }catch{return attempted?"unknown":"focus";}
 }
 static string CheckAddress(IntPtr hwnd,AutomationElement root,string tabToken,string addressToken,string previous,string expected){
  try{
   AutomationElement e;ValuePattern value;
   string status=AddressFocusProof(hwnd,root,tabToken,addressToken,previous,out e,out value);
   if(status!="ok")return status;
   if(expected!=null&&(!SafeAddress(expected)||value.Current.Value!=expected))return "readback";
   status=AddressFocusProof(hwnd,root,tabToken,addressToken,previous,out e,out value);
   if(status!="ok")return status;
   return expected==null||value.Current.Value==expected?"ok":"readback";
  }catch{return "focus";}
 }
 static bool DocumentValid(IntPtr hwnd,AutomationElement doc,string token){
  if(doc==null||doc.Current.IsOffscreen||!TargetValid(hwnd,token))return false;
  var active=ActiveDocument(AutomationElement.FromHandle(hwnd));
  return active!=null&&Automation.Compare(active,doc);
 }
 static string SeriesId(string raw){
  Uri u;
  if(!Uri.TryCreate(raw,UriKind.Absolute,out u)||u.Scheme!="https"||!u.IsDefaultPort||!String.IsNullOrEmpty(u.UserInfo))return null;
  if(u.Host!="www.supernatural-spn.com"&&u.Host!="supernatural-spn.com")return null;
  var m=Regex.Match(u.AbsolutePath,@"^/episodes/(\d{1,2})-sezon-(\d{1,2})-seri(?:a|ya)(?:-\d+)?/?$",RegexOptions.IgnoreCase);
  return m.Success?m.Groups[1].Value+":"+m.Groups[2].Value:null;
 }
 static bool SeriesValid(IntPtr hwnd,AutomationElement doc,string expected,string token){
  return expected!=null&&DocumentValid(hwnd,doc,token)&&SeriesId(DocumentUrl(doc))==expected;
 }
 static string YTId(string raw){
  Uri u;
  if(!Uri.TryCreate(raw,UriKind.Absolute,out u) || u.Scheme!="https" || !u.IsDefaultPort || !String.IsNullOrEmpty(u.UserInfo))return null;
  string host=u.Host.ToLowerInvariant(), id=null;
  if(host=="youtu.be"){
   string[] parts=u.AbsolutePath.Trim('/').Split('/');
   if(parts.Length==1)id=parts[0];
  }
  else if(host=="youtube.com"||host=="www.youtube.com"||host=="m.youtube.com"||host=="music.youtube.com"){
   if(u.AbsolutePath=="/watch"){
    foreach(string pair in u.Query.TrimStart('?').Split('&')){
     if(pair.StartsWith("v=",StringComparison.Ordinal)){id=pair.Substring(2);break;}
    }
   }else{
    string[] parts=u.AbsolutePath.Trim('/').Split('/');
    if(parts.Length==2&&(parts[0]=="shorts"||parts[0]=="live"))id=parts[1];
   }
  }
  return id!=null&&Regex.IsMatch(id,@"^[A-Za-z0-9_-]{11}$")?id:null;
 }
 static AutomationElement YTPlayer(AutomationElement doc){
  var selector=new OrCondition(
   new PropertyCondition(AutomationElement.AutomationIdProperty,"movie_player"),
   new PropertyCondition(AutomationElement.NameProperty,"YouTube Video Player",PropertyConditionFlags.IgnoreCase),
   new PropertyCondition(AutomationElement.NameProperty,"Видеопроигрыватель YouTube",PropertyConditionFlags.IgnoreCase),
   new PropertyCondition(AutomationElement.NameProperty,"Проигрыватель YouTube",PropertyConditionFlags.IgnoreCase));
  var players=doc.FindAll(TreeScope.Descendants,selector).Cast<AutomationElement>()
   .Where(e=>e.Current.IsEnabled&&!e.Current.IsOffscreen).ToArray();
  return players.Length==1?players[0]:null;
 }
 static AutomationElement[] YTHits(AutomationElement parent,ControlType type,string regex){
  return parent.FindAll(TreeScope.Descendants,new PropertyCondition(AutomationElement.ControlTypeProperty,type))
   .Cast<AutomationElement>().Where(e=>e.Current.IsEnabled&&!e.Current.IsOffscreen&&Match(Name(e),regex)).ToArray();
 }
 static AutomationElement YTOne(AutomationElement parent,ControlType type,string regex){
  var found=YTHits(parent,type,regex);
  return found.Length==1?found[0]:null;
 }
 static bool YTValid(IntPtr hwnd,AutomationElement doc,string expected,string token){
  return expected!=null&&DocumentValid(hwnd,doc,token)&&YTId(DocumentUrl(doc))==expected;
 }
 static bool YTInvoke(AutomationElement e){
  object pat;
  if(e!=null&&e.TryGetCurrentPattern(InvokePattern.Pattern,out pat)){
   ((InvokePattern)pat).Invoke();return true;
  }
  if(e!=null&&e.TryGetCurrentPattern(TogglePattern.Pattern,out pat)){
   ((TogglePattern)pat).Toggle();return true;
  }
  return false;
 }
 static string YTButton(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string invokePattern,string donePattern){
  // Idempotent requests check current accessible labels before clicking.
  if(!YTValid(hwnd,doc,expected,token))return null;
  var invokes=YTHits(player,ControlType.Button,invokePattern);
  var done=donePattern==null?new AutomationElement[0]:YTHits(player,ControlType.Button,donePattern);
  if(invokes.Length>1||done.Length>1||(invokes.Length>0&&done.Length>0))return null;
  if(done.Length==1)return YTValid(hwnd,doc,expected,token)?"ok":null;
  var e=invokes.Length==1?invokes[0]:null;
  if(e==null||!YTValid(hwnd,doc,expected,token)||!YTInvoke(e))return null;
  if(donePattern==null)return "sent";
  for(int i=0;i<3;i++){
   System.Threading.Thread.Sleep(150);
   if(!YTValid(hwnd,doc,expected,token))break;
   if(YTOne(player,ControlType.Button,donePattern)!=null)return "ok";
  }
  return "sent";
 }
 static double YTTime(string s){
  var parts=s.Split(':');
  double v=0;
  foreach(string p in parts){double x;if(!Double.TryParse(p,out x))return -1;v=v*60+x;}
  return v;
 }
 static double YTDuration(AutomationElement slider){
  object pat;
  var text=Name(slider)+" "+slider.Current.HelpText+" "+slider.Current.ItemStatus;
  if(slider.TryGetCurrentPattern(ValuePattern.Pattern,out pat))text+=" "+((ValuePattern)pat).Current.Value;
  var m=Regex.Match(text,@"\b(\d+:\d{2}(?::\d{2})?)\s*(?:of|из|/)\s*(\d+:\d{2}(?::\d{2})?)",RegexOptions.IgnoreCase);
  return m.Success?YTTime(m.Groups[2].Value):-1;
 }
 static string YTRange(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string op,string raw){
  bool volume=op.StartsWith("volume_");
  var e=YTOne(player,ControlType.Slider,volume?@"^(Volume|Громкость)(?:\s.*)?$":@"^(Seek slider|Seek|Timeline|Ползунок (?:временной шкалы|перемотки)|Перемотка|Шкала времени)(?:\s.*)?$");
  object pat;
  if(e==null||!e.TryGetCurrentPattern(RangeValuePattern.Pattern,out pat))return null;
  var rp=(RangeValuePattern)pat;
  var r=rp.Current;
  if(r.IsReadOnly||r.Maximum<=r.Minimum)return null;
  double span=r.Maximum-r.Minimum, target, tolerance;
  if(volume){
   tolerance=Math.Max(.001,span*.01);
   if(op=="volume_up")target=r.Value+span*.1;
   else if(op=="volume_down")target=r.Value-span*.1;
   else{
    double n;
    if(!Double.TryParse(raw,System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out n)||Double.IsNaN(n)||Double.IsInfinity(n)||n<0||n>1)return null;
    target=r.Minimum+span*n;
   }
  }else if(op=="restart"){target=r.Minimum;tolerance=Math.Max(.00001,span*.0001);}
  else{
   double seconds;
   if(!Double.TryParse(raw,System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out seconds)||Double.IsNaN(seconds)||Double.IsInfinity(seconds)||seconds<1||seconds>600)return null;
   var duration=YTDuration(e); // Never guess whether the range is seconds or percent.
   if(duration<=0)return null;
   target=r.Value+span*seconds/duration*(op=="seek_back"?-1:1);
   tolerance=Math.Max(.000001,span/duration*1.2);
  }
  target=Math.Min(r.Maximum,Math.Max(r.Minimum,target));
  if(!YTValid(hwnd,doc,expected,token))return null;
  rp.SetValue(target);
  System.Threading.Thread.Sleep(160);
  // A successful UIA call is not proof that the site accepted the new value.
  if(!YTValid(hwnd,doc,expected,token))return "sent";
  return Math.Abs(rp.Current.Value-target)<=tolerance?"ok":"sent";
 }
 static string YTCaptions(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string op){
  var e=YTOne(player,ControlType.Button,@"^(Subtitles(?:/closed captions)?|Closed captions|Субтитры)(?:\s*\(c\))?$");
  object pat;
  if(e==null||!YTValid(hwnd,doc,expected,token))return null;
  if(op=="captions_toggle")return YTInvoke(e)?"sent":null;
  if(!e.TryGetCurrentPattern(TogglePattern.Pattern,out pat))return null;
  var toggle=(TogglePattern)pat;
  var want=op=="captions_on"?ToggleState.On:ToggleState.Off;
  if(toggle.Current.ToggleState==want)return YTValid(hwnd,doc,expected,token)?"ok":null;
  if(toggle.Current.ToggleState==ToggleState.Indeterminate||!YTValid(hwnd,doc,expected,token))return null;
  toggle.Toggle();System.Threading.Thread.Sleep(160);
  return YTValid(hwnd,doc,expected,token)&&toggle.Current.ToggleState==want?"ok":"sent";
 }
 static string YTControl(IntPtr hwnd,AutomationElement doc,string op,string expectedUrl,string raw,string token){
  string expected=YTId(expectedUrl);
  if(expected==null||!YTValid(hwnd,doc,expected,token))return null;
  var p=YTPlayer(doc);
  if(p==null)return null; // Never activate arbitrary Play buttons elsewhere on YouTube.
  const string play=@"^(Воспроизвести|Смотреть|Play)(?:\s*\(k\))?$";
  const string pause=@"^(Приостановить|Пауза|Pause)(?:\s*\(k\))?$";
  const string mute=@"^(Отключить звук|Выключить звук|Mute)(?:\s*\(m\))?$";
  const string unmute=@"^(Включить звук|Unmute)(?:\s*\(m\))?$";
  const string full=@"^(Во весь экран|На весь экран|Полноэкранный режим|Full screen|Fullscreen)(?:\s*\(f\))?$";
  const string exitFull=@"^(?:(?:Выйти из полноэкранного режима|Выйти из режима полного экрана|Exit full screen|Exit fullscreen)(?:\s*\(f\))?|Обычный режим\s*\(f\))$";
  const string theater=@"^(Театральный режим|Режим кинотеатра|Theater mode|Theatre mode)(?:\s*\(t\))?$";
  const string normal=@"^(?:(?:Вид по умолчанию|Default view)(?:\s*\(t\))?|Обычный режим\s*\(t\))$";
  switch(op){
   case "play":return YTButton(hwnd,doc,p,expected,token,play,pause);
   case "pause":return YTButton(hwnd,doc,p,expected,token,pause,play);
   case "toggle_play":return YTButton(hwnd,doc,p,expected,token,play+"|"+pause,null);
   case "mute":return YTButton(hwnd,doc,p,expected,token,mute,unmute);
   case "unmute":return YTButton(hwnd,doc,p,expected,token,unmute,mute);
   case "fullscreen_on":return YTButton(hwnd,doc,p,expected,token,full,exitFull);
   case "fullscreen_off":return YTButton(hwnd,doc,p,expected,token,exitFull,full);
   case "fullscreen_toggle":return YTButton(hwnd,doc,p,expected,token,full+"|"+exitFull,null);
   case "theater_on":return YTButton(hwnd,doc,p,expected,token,theater,normal);
   case "theater_off":return YTButton(hwnd,doc,p,expected,token,normal,theater);
   case "theater_toggle":return YTButton(hwnd,doc,p,expected,token,theater+"|"+normal,null);
   case "captions_on":case "captions_off":case "captions_toggle":return YTCaptions(hwnd,doc,p,expected,token,op);
   case "volume_up":case "volume_down":case "volume_set":case "seek_forward":case "seek_back":
    return YTRange(hwnd,doc,p,expected,token,op,raw);
   case "restart":
    var reset=YTRange(hwnd,doc,p,expected,token,op,raw);
    if(reset!="ok")return reset;
    return YTButton(hwnd,doc,p,expected,token,play,pause)??"sent";
   case "next":return YTButton(hwnd,doc,p,expected,token,@"^(Next(?: video)?|Следующее(?: видео)?)(?:\s*\(shift\+n\))?$",null);
   case "previous":return YTButton(hwnd,doc,p,expected,token,@"^(Previous(?: video)?|Предыдущее(?: видео)?)(?:\s*\(shift\+p\))?$",null);
   case "miniplayer":return YTButton(hwnd,doc,p,expected,token,@"^(Miniplayer|Мини.?плеер)(?:\s*\(i\))?$",null);
  }
  return null;
 }

 const string SPNPlay=@"^(Воспроизвести|Играть|Play|Продолжить)(?:\s*\(k\))?$";
 const string SPNPause=@"^(Приостановить|Пауза|Pause)(?:\s*\(k\))?$";
 const string SPNMute=@"^(Отключить звук|Выключить звук|Mute)(?:\s*\(m\))?$";
 const string SPNUnmute=@"^(Включить звук|Unmute)(?:\s*\(m\))?$";
 const string SPNFull=@"^(На весь экран|Во весь экран|Полноэкранный режим|Full screen|Fullscreen)(?:\s*\(f\))?$";
 const string SPNExitFull=@"^(Выход из полноэкранного(?: режима)?|Выйти из полноэкранного(?: режима)?|Выход из режима полного экрана|Выйти из режима полного экрана|Exit fullscreen|Exit full screen)(?:\s*\(f\))?$";
 const string SPNTimeline=@"^(Временная шкала|Шкала времени|Перемотка|Ползунок перемотки|Timeline|Seek slider|Seek)(?:\s+.*)?$";
 const string SPNVolume=@"^(Громкость|Volume)(?:\s+.*)?$";
 const string SPNSpeed=@"^(Скорость воспроизведения|Playback speed)(?:\s+.*)?$";
 const string SPNCaptions=@"^(Субтитры|Subtitles|Closed captions)(?:\s*\(c\))?$";
 static bool Finite(double x){return !Double.IsNaN(x)&&!Double.IsInfinity(x);}
 static string SeriesButton(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string action,string done){
  if(!SeriesValid(hwnd,doc,expected,token))return null;
  var a=YTHits(player,ControlType.Button,action);var d=YTHits(player,ControlType.Button,done);
  if(a.Length>1||d.Length>1||(a.Length>0&&d.Length>0))return "unsupported";
  if(d.Length==1)return SeriesValid(hwnd,doc,expected,token)?"ok":null;
  if(a.Length!=1)return "unsupported";
  var e=a[0];object pat;
  if(!e.TryGetCurrentPattern(InvokePattern.Pattern,out pat))return "unsupported";
  if(!SeriesValid(hwnd,doc,expected,token)||!e.Current.IsEnabled||e.Current.IsOffscreen||!Match(Name(e),action)||GetForegroundWindow()!=hwnd)return null;
  // From this point onward an exception is an uncertain mutation, not a retry.
  try{
   ((InvokePattern)pat).Invoke();System.Threading.Thread.Sleep(180);
   if(!SeriesValid(hwnd,doc,expected,token))return "sent";
   return YTHits(player,ControlType.Button,done).Length==1&&YTHits(player,ControlType.Button,action).Length==0?"ok":"sent";
  }catch{return "sent";}
 }
 static string SeriesToggleButton(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string a,string b){
  var left=YTHits(player,ControlType.Button,a);var right=YTHits(player,ControlType.Button,b);
  if(left.Length==1&&right.Length==0)return SeriesButton(hwnd,doc,player,expected,token,a,b);
  if(right.Length==1&&left.Length==0)return SeriesButton(hwnd,doc,player,expected,token,b,a);
  return "unsupported";
 }
 static string SeriesRange(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string op,string raw){
  bool volume=op.StartsWith("volume-"), speed=op.StartsWith("speed-");
  string label=volume?SPNVolume:speed?SPNSpeed:SPNTimeline;
  var e=YTOne(player,ControlType.Slider,label);object pat;
  if(e==null||!e.TryGetCurrentPattern(RangeValuePattern.Pattern,out pat))return "unsupported";
  var rp=(RangeValuePattern)pat;var r=rp.Current;
  if(r.IsReadOnly||!Finite(r.Minimum)||!Finite(r.Maximum)||!Finite(r.Value)||r.Maximum<=r.Minimum)return "unsupported";
  double span=r.Maximum-r.Minimum,target,tolerance,n,delta=0;bool relative=false;
  if(volume){
   tolerance=Math.Max(.001,span*.01);
   if(op=="volume-up"){relative=true;delta=span*.1;target=r.Value+delta;}
   else if(op=="volume-down"){relative=true;delta=-span*.1;target=r.Value+delta;}
   else if(op=="volume-set"&&Double.TryParse(raw,System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out n)&&Finite(n)&&n>=0&&n<=1)target=r.Minimum+span*n;
   else return "unsupported";
  }else if(speed){
   // Only a true multiplier-labelled range, not a percent/index control.
   if(r.Minimum<.25||r.Maximum>4||r.Minimum>1||r.Maximum<1)return "unsupported";
   tolerance=.025;
   if(op=="speed-up"){relative=true;delta=.25;target=r.Value+delta;}
   else if(op=="speed-down"){relative=true;delta=-.25;target=r.Value+delta;}
   else if(op=="speed-set"&&Double.TryParse(raw,System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out n)&&Finite(n)&&n>=r.Minimum&&n<=r.Maximum)target=n;
   else return "unsupported";
  }else if(op=="restart"){target=r.Minimum;tolerance=Math.Max(.00001,span*.0001);}
  else if(op=="seek"&&Double.TryParse(raw,System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out n)&&Finite(n)&&Math.Abs(n)>=1&&Math.Abs(n)<=600){
   var duration=YTDuration(e);
   // Legacy VK UIA exposes a zero-based seconds timeline. Prefer explicit
   // duration text; do not treat a generic 0-100 percentage/index as seconds.
   if(duration<=0&&r.Minimum==0&&r.Maximum>=300&&r.Maximum<=21600)duration=r.Maximum;
   if(duration<=0||!Finite(duration))return "unsupported";
   relative=true;delta=span*n/duration;target=r.Value+delta;tolerance=Math.Max(.000001,span/duration*1.5);
  }else return "unsupported";
  if(!SeriesValid(hwnd,doc,expected,token)||!e.Current.IsEnabled||e.Current.IsOffscreen||!Match(Name(e),label))return null;
  // Re-read range immediately before the one write: stale bounds are refusal.
  var now=rp.Current;
  if(now.IsReadOnly||now.Minimum!=r.Minimum||now.Maximum!=r.Maximum||!Finite(now.Value))return "unsupported";
  if(relative)target=now.Value+delta;
  target=Math.Min(now.Maximum,Math.Max(now.Minimum,target));
  if(GetForegroundWindow()!=hwnd)return null;
  if(Math.Abs(now.Value-target)<=tolerance)return "ok";
  try{
   rp.SetValue(target);System.Threading.Thread.Sleep(180);
   if(!SeriesValid(hwnd,doc,expected,token))return "sent";
   var confirmed=rp.Current;
   return confirmed.Minimum==r.Minimum&&confirmed.Maximum==r.Maximum&&Math.Abs(confirmed.Value-target)<=tolerance?"ok":"sent";
  }catch{return "sent";}
 }
 static string SeriesCaptions(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string op){
  var e=YTOne(player,ControlType.Button,SPNCaptions);object pat;
  if(e==null||!e.TryGetCurrentPattern(TogglePattern.Pattern,out pat))return "unsupported";
  var toggle=(TogglePattern)pat;var state=toggle.Current.ToggleState;
  if(state==ToggleState.Indeterminate||!SeriesValid(hwnd,doc,expected,token))return "unsupported";
  var want=op=="captions-on"?ToggleState.On:op=="captions-off"?ToggleState.Off:state==ToggleState.On?ToggleState.Off:ToggleState.On;
  if(state==want)return "ok";
  if(!e.Current.IsEnabled||e.Current.IsOffscreen||!Match(Name(e),SPNCaptions)||toggle.Current.ToggleState!=state||!SeriesValid(hwnd,doc,expected,token)||GetForegroundWindow()!=hwnd)return null;
  try{
   toggle.Toggle();System.Threading.Thread.Sleep(180);
   return SeriesValid(hwnd,doc,expected,token)&&toggle.Current.ToggleState==want?"ok":"sent";
  }catch{return "sent";}
 }
 static string SeriesControl(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,string op,string raw){
  if(!SeriesValid(hwnd,doc,expected,token))return null;
  switch(op){
   case "fullscreen-toggle":return SeriesToggleButton(hwnd,doc,player,expected,token,SPNFull,SPNExitFull);
   case "play-toggle":return SeriesToggleButton(hwnd,doc,player,expected,token,SPNPlay,SPNPause);
   case "mute":return SeriesButton(hwnd,doc,player,expected,token,SPNMute,SPNUnmute);
   case "unmute":return SeriesButton(hwnd,doc,player,expected,token,SPNUnmute,SPNMute);
   case "restart":case "volume-set":case "volume-up":case "volume-down":case "speed-set":case "speed-up":case "speed-down":return SeriesRange(hwnd,doc,player,expected,token,op,raw);
   case "captions-on":case "captions-off":case "captions-toggle":return SeriesCaptions(hwnd,doc,player,expected,token,op);
  }
  return "unsupported";
 }
 // Fullscreen coordinates are read-only. Return a point only if a single exact
 // current player button owns that point and the tab remains pinned. Never guess exit.
 static string SeriesFullscreenPoint(IntPtr hwnd,AutomationElement doc,AutomationElement player,string expected,string token,bool enter){
  var requested=YTHits(player,ControlType.Button,enter?SPNFull:SPNExitFull);
  var done=YTHits(player,ControlType.Button,enter?SPNExitFull:SPNFull);
  if(requested.Length>1||done.Length>1||(requested.Length>0&&done.Length>0))return null;
  if(done.Length==1)return SeriesValid(hwnd,doc,expected,token)?"":null;
  if(requested.Length!=1)return null;
  var e=requested[0];var bounds=e.Current.BoundingRectangle;
  if(bounds.IsEmpty)return null;
  var pt=new System.Windows.Point(bounds.X+bounds.Width/2,bounds.Y+bounds.Height/2);
  var hit=AutomationElement.FromPoint(pt);
  for(int i=0;i<6&&hit!=null&&!Automation.Compare(hit,e);i++)hit=TreeWalker.RawViewWalker.GetParent(hit);
  if(!SeriesValid(hwnd,doc,expected,token))return null;
  if(hit==null||!Automation.Compare(hit,e))return enter?"enter":null;
  return String.Format(System.Globalization.CultureInfo.InvariantCulture,"{0} {1}",(int)pt.X,(int)pt.Y);
 }
 [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
 static int Main(string[] args){
  SetProcessDPIAware();
  Console.OutputEncoding=new UTF8Encoding(false);
  try{
   var hwnd=new IntPtr(long.Parse(args[0]));
   var root=AutomationElement.FromHandle(hwnd);
   // An old helper sees an unknown operation, never a legacy mutation.
   bool guarded=args.Length>=3 && args[1]=="command-v3";
   if(guarded)args=args.Where((v,i)=>i!=1).ToArray();
   var op=args[1];
   if(op=="tab-map-v3"){
    if(args.Length!=3||SelectedToken(root)!=args[2])return 1;
    var table=TabTable(BrowserTabs(root));
    if(SelectedToken(root)!=args[2])return 1;
    Console.Write(table);return 0;
   }
   if(op=="tab-id"){
    string token=SelectedToken(root);
    if(token==null)return 1;
    Console.Write(token);return 0;
   }
   if(op=="tab-ids"){
    foreach(var e in BrowserTabs(root)){
     string token=ElementToken(e);
     if(token==null)return 1;
     Console.WriteLine(token);
    }
    return 0;
   }
   if(op=="address-set-v4"){
    if(!guarded||args.Length!=5)return 1;
    Console.Write(SetAddress(hwnd,root,args[2],args[3],args[4]));return 0;
   }
   if(op=="address-check-v4"){
    if(guarded||(args.Length!=5&&args.Length!=6))return 1;
    Console.Write(CheckAddress(hwnd,root,args[2],args[3],args[4],args.Length==6?args[5]:null));return 0;
   }
   if(op=="address-focused"){
    if(args.Length<3||!TargetValid(hwnd,args[2]))return 1;
    var e=AutomationElement.FocusedElement;
    object value;
    if(e==null)return 1;
    // Edge can focus the edit inside a named address ComboBox rather than
    // the named element itself. Accept that exact browser-chrome parent only.
    var control=e.Current.ControlType;
    if(control!=ControlType.Edit&&control!=ControlType.ComboBox)return 1;
    if(!IsBrowserChrome(root,e)||!e.Current.IsEnabled||e.Current.IsOffscreen||!e.Current.HasKeyboardFocus||
       !e.TryGetCurrentPattern(ValuePattern.Pattern,out value)||((ValuePattern)value).Current.IsReadOnly)return 1;
    bool addressLabel=AddressIdentity(e);
    if(!addressLabel){
     var owner=TreeWalker.RawViewWalker.GetParent(e);
     addressLabel=owner!=null&&IsBrowserChrome(root,owner)&&
      (owner.Current.ControlType==ControlType.Edit||owner.Current.ControlType==ControlType.ComboBox)&&AddressIdentity(owner);
    }
    if(!addressLabel||!TargetValid(hwnd,args[2]))return 1;
    var focused=AutomationElement.FocusedElement;
    return focused!=null&&Automation.Compare(focused,e)&&e.Current.HasKeyboardFocus?0:1;
   }
   if(op=="tabs"||op=="select"||op=="select-index"){
    var tabs=BrowserTabs(root);
    if(op=="tabs"){
     foreach(var e in tabs)Console.WriteLine(Name(e).Replace("\n"," "));
     return 0;
    }
    if(!guarded||args.Length!=6||!TargetValid(hwnd,args[3])||TableDigest(tabs)!=args[5])return 1;
    AutomationElement selected=null;
    if(op=="select"){
     var hits=tabs.Where(e=>Name(e)==args[2]).ToArray();
     if(hits.Length!=1)return 1;
     selected=hits[0];
    }else{
     int idx;
     if(!Int32.TryParse(args[2],out idx)||tabs.Length==0)return 1;
     if(idx==-1)idx=tabs.Length;
     if(idx<1||idx>tabs.Length)return 1;
     selected=tabs[idx-1];
    }
    object selection;
    string targetToken=ElementToken(selected);
    if(targetToken==null||!selected.Current.IsEnabled||
       !selected.TryGetCurrentPattern(SelectionItemPattern.Pattern,out selection)||!TargetValid(hwnd,args[3]))return 1;
    if(targetToken!=args[4] || TableDigest(BrowserTabs(root))!=args[5] ||
       !TargetValid(hwnd,args[3]) || ElementToken(selected)!=args[4])return 1;
    try{
     ((SelectionItemPattern)selection).Select();
     for(int i=0;i<4;i++){
      if(TargetValid(hwnd,targetToken)){Console.Write(targetToken);return 0;}
      System.Threading.Thread.Sleep(100);
     }
    }catch{}
    // Select may have changed the browser before reporting an exception or
    // before UIA attests the result. Do not invite a blind retry.
    Console.Write("sent");return 0;
   }
   if(op=="snapshot"){
    string token=SelectedToken(root);
    if(token==null)return 1;
    var observed=ActiveDocument(root);
    string actual=DocumentUrl(observed);
    if(SelectedToken(root)!=token)return 1;
    Console.Write(token+"\n"+actual);return 0;
   }
   var doc=ActiveDocument(root);
   if(doc==null||doc.Current.IsOffscreen)return 1;
   object pat;
   string url=DocumentUrl(doc);
   if(op=="url"){Console.Write(url);return 0;}
   if(op=="read"){
    if(args.Length<3||!DocumentValid(hwnd,doc,args[2]))return 1;
    if(!doc.TryGetCurrentPattern(TextPattern.Pattern,out pat))return 1;
    string value=((TextPattern)pat).DocumentRange.GetText(12000);
    if(!DocumentValid(hwnd,doc,args[2]))return 1;
    Console.Write(value);return 0;
   }
   if(op.StartsWith("yt-")){
    if(!guarded||args.Length!=5)return 1;
    string result=YTControl(hwnd,doc,op.Substring(3),args[2],args[3],args[4]);
    if(result==null)return 1;
    Console.Write(result);return 0;
   }
   if(SeriesId(url)==null||GetForegroundWindow()!=hwnd)return 1;
   bool readProbe=op=="probe", extended=op.StartsWith("spn-");
   if(extended&&(!guarded||args.Length!=5))return 1;
   string episode=readProbe?SeriesId(url):(args.Length>=4?SeriesId(args[2]):null);
   string selectedTab=readProbe?SelectedToken(root):(args.Length>=4?(extended?args[4]:args[3]):null);
   if(!SeriesValid(hwnd,doc,episode,selectedTab))return 1;
   var players=doc.FindAll(TreeScope.Descendants,new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Document),new PropertyCondition(AutomationElement.NameProperty,"VK Video Player")))
     .Cast<AutomationElement>().Where(p=>!p.Current.IsOffscreen).ToArray();
   if(players.Length!=1){
    // Only a validated zero-player observation precedes every mutation path.
    // Multiple candidates or any failed identity check remain uncertain.
    if(players.Length==0&&op=="start"&&guarded&&args.Length==4&&SeriesValid(hwnd,doc,episode,selectedTab)){
     Console.Write("not-ready");return 0;
    }
    return 1;
   }
   var player=players[0];
   if(extended){
    var result=SeriesControl(hwnd,doc,player,episode,selectedTab,op.Substring(4),args[3]);
    if(result==null)return 1;Console.Write(result);return 0;
   }
   if(op=="full"||op=="full-exit"){
    var result=SeriesFullscreenPoint(hwnd,doc,player,episode,selectedTab,op=="full");
    if(result==null)return 1;Console.Write(result);return 0;
   }
   if(op=="center"){
    var r=player.Current.BoundingRectangle;
    foreach(double x in new double[]{.5,.3,.7,.2,.8}){
     var pt=new System.Windows.Point(r.X+r.Width*x,r.Y+r.Height*.48);
     var hit=AutomationElement.FromPoint(pt);
     for(int i=0;i<10 && hit!=null;i++){
      if(hit.Current.ControlType==ControlType.Button || hit.Current.ControlType==ControlType.Hyperlink)break;
      if(Automation.Compare(hit,player)){
       if(!SeriesValid(hwnd,doc,episode,selectedTab))return 1;
       Console.WriteLine("{0} {1}",(int)pt.X,(int)pt.Y);return 0;
      }
      hit=TreeWalker.RawViewWalker.GetParent(hit);
     }
    }
    return 1;
   }
   if(op=="point"){
    var pos=player.Current.BoundingRectangle;
    if(pos.IsEmpty||!SeriesValid(hwnd,doc,episode,selectedTab))return 1;
    Console.WriteLine("{0} {1}",(int)(pos.X+pos.Width*.6),(int)(pos.Y+pos.Height*.65));return 0;
   }
   var items=player.FindAll(TreeScope.Descendants,new OrCondition(new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Button),new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Slider)));
   int seconds;
   bool seek=Int32.TryParse(op,out seconds);
   if((seek||op=="pause"||op=="play"||op=="start")&&(!guarded||args.Length!=4))return 1;
   if(seek){
    var result=SeriesRange(hwnd,doc,player,episode,selectedTab,"seek",op);
    if(result==null)return 1;Console.Write(result);return 0;
   }
   if(op=="pause"||op=="play"||op=="start"){
    var playButtons=YTHits(player,ControlType.Button,SPNPlay);var pauseButtons=YTHits(player,ControlType.Button,SPNPause);
    if(playButtons.Length>1||pauseButtons.Length>1||(playButtons.Length>0&&pauseButtons.Length>0))return 1;
   }
   // A global Windows media session cannot be proven to belong to this selected tab.
   // Do not use it as a mutating fallback for a tab-scoped request.
   foreach(AutomationElement e in items){
    if(op!="probe"&&(!e.Current.IsEnabled||e.Current.IsOffscreen))continue;
    var name=Name(e);
    if(Match(name,"временной шкалы|timeline|seek") && e.TryGetCurrentPattern(RangeValuePattern.Pattern,out pat)){
     var range=(RangeValuePattern)pat;
     var info=range.Current;
     if(op=="probe")Console.WriteLine("{0} / {1} {2}",info.Value,info.Maximum,info.IsReadOnly);
    }
    if(op=="probe"){Console.WriteLine(name);continue;}
    if(op=="pause"&&Match(name,"^(Смотреть|Воспроизвести|Play)$")){
     if(!SeriesValid(hwnd,doc,episode,selectedTab))return 1;
     Console.Write("ok");return 0;
    }
    if((op=="play"||op=="start")&&Match(name,"^(Приостановить|Пауза|Pause)$")){
     if(!SeriesValid(hwnd,doc,episode,selectedTab))return 1;
     Console.Write("ok");return 0;
    }
    string re=op=="start"||op=="play"?"^(Играть|Воспроизвести|Play|Продолжить)$":op=="pause"?"^(Пауза|Pause|Приостановить)$":"(?!)";
    if(Match(name,re)&&SeriesValid(hwnd,doc,episode,selectedTab)){
     if(e.TryGetCurrentPattern(InvokePattern.Pattern,out pat)&&SeriesValid(hwnd,doc,episode,selectedTab)){
      try{((InvokePattern)pat).Invoke();}
      catch{Console.Write("sent");return 0;}
      string done=op=="pause"?"^(Смотреть|Воспроизвести|Play)$":"^(Приостановить|Пауза|Pause)$";
      for(int i=0;i<3;i++){
       System.Threading.Thread.Sleep(150);
       if(!SeriesValid(hwnd,doc,episode,selectedTab))break;
       if(YTOne(player,ControlType.Button,done)!=null){Console.Write("ok");return 0;}
      }
      Console.Write("sent");return 0;
     }
    }
   }
   // Reaching here means the entire scan completed without entering an
   // invoke or already-playing return path. A validated start can wait.
   if(op=="start"&&guarded&&args.Length==4&&SeriesValid(hwnd,doc,episode,selectedTab)){
    Console.Write("not-ready");return 0;
   }
   // No global media-session fallback for unverified tab ownership.
  }catch(Exception ex){Console.Error.Write(ex.Message);}
  return 1;
 }
}
