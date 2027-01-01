// JARVIS 0.1.78. Single use, own controls only. No arbitrary HWND, keys or paths.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Automation;
using System.Windows.Forms;

sealed class OwnedActions : Form {
    [DllImport("kernel32.dll")] static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool member);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point p);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsZoomed(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(uint flags,bool inherit,uint access);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr h);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern bool GetUserObjectInformation(IntPtr h,int index,StringBuilder name,int bytes,out int length);
    [StructLayout(LayoutKind.Sequential)] struct InputTime { public uint size,stamp; }
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref InputTime info);
    static bool SafeDesktop() {
        IntPtr h=OpenInputDesktop(0,false,1);
        if(h==IntPtr.Zero) return false;
        var name=new StringBuilder(64); int length;
        try { return GetUserObjectInformation(h,2,name,128,out length) && name.ToString()=="Default"; }
        finally { CloseDesktop(h); }
    }
    static uint Stamp() {
        var t=new InputTime {size=8};
        if(!GetLastInputInfo(ref t)) throw new InvalidOperationException();
        return t.stamp;
    }
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false,true);
    static readonly string[] Verbs={"activate","click","scroll","type","select","minimize","maximize"};
    static readonly string[] Labels={"Активировать окно и выбрать поле «Пример»","Нажать кнопку «Проверить»","Прокрутить список на три строки вниз","Ввести в поле «Пример» текст","Выделить весь пример (Ctrl+A)","Свернуть окно","Развернуть окно"};
    readonly TextBox field=new TextBox {Name="Example",AccessibleName="Пример",ShortcutsEnabled=false,MaxLength=48};
    readonly ListBox list=new ListBox {Name="Rows",AccessibleName="Список"};
    readonly Button test=new Button {Name="Test",Text="Проверить",AccessibleName="Проверить"};
    readonly Label result=new Label {Text="Ожидание разрешения"};
    readonly int verb;
    readonly string input;
    readonly int pid=Process.GetCurrentProcess().Id;
    readonly Stopwatch lifetime=Stopwatch.StartNew();
    Control target;
    Rectangle bounds,window;
    IntPtr handle,root;
    uint stamp;
    int clicks;
    int code=2;
    bool armed;
    readonly StreamReader reader;
    readonly StreamWriter writer;
    OwnedActions(int v,string text,StreamReader r,StreamWriter w) {
        verb=v;input=text;reader=r;writer=w;
        Text="JARVIS • Тестовое окно"; StartPosition=FormStartPosition.CenterScreen;
        ClientSize=new Size(470,292);AutoScaleMode=AutoScaleMode.Dpi;
        Font=new Font("Segoe UI",10);FormBorderStyle=FormBorderStyle.FixedSingle;
        var title=new Label {Text="Пример • Только локальная проверка"};
        title.SetBounds(20,14,430,28);field.SetBounds(20,45,425,30);
        list.SetBounds(20,85,425,110);test.SetBounds(20,200,180,38);result.SetBounds(20,249,425,34);
        for(int i=1;i<=40;i++) list.Items.Add("Строка "+i);
        if(v==4) field.Text="Пример";
        test.Click+=delegate {if(armed) {clicks++;result.Text="Кнопка нажата";}};
        Controls.AddRange(new Control[]{title,field,list,test,result});
        ActiveControl=list;
        target=v==1?(Control)test:v==2?(Control)list:(Control)field;
        Shown+=delegate { BeginInvoke(new Action(Authorize)); };
    }
    bool Consent() {
        using(var d=new Form {Text="JARVIS • Разрешение на одно действие",ClientSize=new Size(470,218),
            StartPosition=FormStartPosition.CenterParent,FormBorderStyle=FormBorderStyle.FixedDialog,
            AutoScaleMode=AutoScaleMode.Dpi,Font=Font,MaximizeBox=false,MinimizeBox=false}) {
            var msg=new Label {Text="Цель — только это тестовое окно JARVIS.\r\n\r\n"+Labels[verb]+
                (verb==3?" «"+input+"»":"")+"\r\n\r\nПосле проверки окно закроется.",UseMnemonic=false};
            msg.SetBounds(18,12,435,144);
            var yes=new Button {Text="Разрешить",DialogResult=DialogResult.OK};
            var no=new Button {Text="Отмена",DialogResult=DialogResult.Cancel};
            yes.SetBounds(178,165,130,38);no.SetBounds(320,165,130,38);
            d.Controls.AddRange(new Control[]{msg,no,yes});d.CancelButton=no;d.ActiveControl=no;
            return d.ShowDialog(this)==DialogResult.OK;
        }
    }
    bool Own(IntPtr h) {
        uint p;return GetWindowThreadProcessId(h,out p)!=0 && p==pid;
    }
    bool Check() {
        if(lifetime.ElapsedMilliseconds>=35000 || !SafeDesktop() || Stamp()!=stamp ||
           !IsHandleCreated || root!=Handle || !Own(root) || Bounds!=window ||
           GetForegroundWindow()!=root || !ContainsFocus || WindowState!=FormWindowState.Normal ||
           !target.IsHandleCreated || target.Handle!=handle || !Own(handle) || !target.Enabled || !target.Visible ||
           target.FindForm()!=this || target.RectangleToScreen(target.ClientRectangle)!=bounds ||
           !Screen.FromControl(this).Bounds.Contains(bounds) || bounds.Width<12 || bounds.Height<12) return false;
        foreach(int x in new int[]{bounds.Left+5,bounds.Left+bounds.Width/2,bounds.Right-6})
            foreach(int y in new int[]{bounds.Top+5,bounds.Top+bounds.Height/2,bounds.Bottom-6})
                if(WindowFromPoint(new Point(x,y))!=handle) return false;
        return true;
    }
    // UIA read on a separate MTA while the WinForms thread pumps messages.
    bool VerifyAutomation() {
        var el=AutomationElement.FromHandle(handle);
        if(el==null) return false;
        var current=el.Current;
        var rect=current.BoundingRectangle;
        return current.ProcessId==pid && current.NativeWindowHandle==handle.ToInt32() &&
            current.IsEnabled && !current.IsPassword && !current.IsOffscreen &&
            rect.Contains(bounds.Left+bounds.Width/2,bounds.Top+bounds.Height/2);
    }
    void Authorize() {
        try {
            if(!SafeDesktop() || !Consent()) { Close();return; }
            stamp=Stamp();handle=target.Handle;root=Handle;window=Bounds;
            bounds=target.RectangleToScreen(target.ClientRectangle);
            if(!Check()) {Close();return;}
            Deactivate+=delegate { if(code==2) Close(); };
            LocationChanged+=delegate { if(code==2) Close(); };
            SizeChanged+=delegate { if(code==2) Close(); };
            var io=new Thread(delegate() {
                try {
                    if(!VerifyAutomation()) {BeginInvoke(new Action(Close));return;}
                    bool valid=(bool)Invoke(new Func<bool>(Check));
                    if(!valid) {BeginInvoke(new Action(Close));return;}
                    writer.WriteLine("READY "+pid+" "+handle.ToInt64()+" "+bounds.X+" "+bounds.Y+" "+bounds.Width+" "+bounds.Height);
                    string grant=reader.ReadLine();
                    if(grant=="GO") BeginInvoke(new Action(Apply));
                    else BeginInvoke(new Action(Close));
                } catch { Environment.Exit(2); }
            });
            io.IsBackground=true;io.SetApartmentState(ApartmentState.MTA);io.Start();
        } catch {Close();}
    }
    void Apply() {
        try {
            if(!Check() || clicks!=0 || list.TopIndex!=0 || field.Text!=(verb==4?"Пример":"")) {Close();return;}
            code=3;
            switch(verb) {
                case 0: Activate();field.Focus();break;
                case 1: armed=true;try {test.PerformClick();} finally {armed=false;}break;
                case 2: list.TopIndex=3;break;
                case 3: field.Focus();if(field.Focused && Check()) field.Text=input;break;
                case 4: field.Focus();if(field.Focused && Check()) field.SelectAll();break;
                case 5: WindowState=FormWindowState.Minimized;break;
                case 6: WindowState=FormWindowState.Maximized;break;
                default: Close();return;
            }
            BeginInvoke(new Action(ReadBack));
        } catch {Close();}
    }
    void ReadBack() {
        try {
            bool ok=false;
            if(SafeDesktop() && Stamp()==stamp && root==Handle && Own(root) && handle==target.Handle && Own(handle)) {
                if(verb==5) ok=IsIconic(root) && WindowState==FormWindowState.Minimized;
                else if(verb==6) ok=IsZoomed(root) && WindowState==FormWindowState.Maximized && GetForegroundWindow()==root;
                else if(Check()) switch(verb) {
                    case 0: ok=field.Focused;break;
                    case 1: ok=clicks==1 && result.Text=="Кнопка нажата";break;
                    case 2: ok=list.TopIndex==3;break;
                    case 3: ok=field.Focused && field.Text==input;break;
                    case 4: ok=field.Focused && field.SelectionStart==0 && field.SelectedText=="Пример";break;
                }
            }
            if(ok) {writer.WriteLine("VERIFIED");code=0;result.Text="Действие подтверждено"; }
        } catch {code=3;}
        Close();
    }
    [STAThread] static int Main(string[] args) {
        try {
            bool member;
            if(args.Length!=0 || !IsProcessInJob(Process.GetCurrentProcess().Handle,IntPtr.Zero,out member) || !member ||
               new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator)) return 2;
            var r=new StreamReader(Console.OpenStandardInput(),Encoding.ASCII);
            var w=new StreamWriter(Console.OpenStandardOutput(),Encoding.ASCII){AutoFlush=true};
            var parts=(r.ReadLine()??"").Split(' ');
            if(parts.Length!=3 || parts[0]!="OWNED1") return 2;
            int v=Array.IndexOf(Verbs,parts[1]);
            if(v<0 || parts[2].Length>160) return 2;
            string text=Utf8.GetString(Convert.FromBase64String(parts[2]));
            if(v==3 ? !Regex.IsMatch(text,@"\A[а-яА-ЯёЁa-zA-Z0-9 .,!?-]{1,48}\z") || text.Trim().Length==0 : text!="") return 2;
            if(!SafeDesktop()) return 2;
            Application.EnableVisualStyles();
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
            using(var form=new OwnedActions(v,text,r,w)) {Application.Run(form);return form.code;}
        } catch {return 3;}
    }
}

