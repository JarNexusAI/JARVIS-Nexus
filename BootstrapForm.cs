using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

public sealed class BootstrapProgress {
    public string Filename, Status;
    public int FileIndex, FileCount;
    public long FileBytes, FileTotal, TotalBytes, TotalExpected;
    public double BytesPerSecond;
}

public sealed class BootstrapForm : Form {
    static readonly Color Canvas=Color.FromArgb(17,20,29), Surface=Color.FromArgb(27,32,44), TextColor=Color.FromArgb(238,242,251), Muted=Color.FromArgb(157,173,197), Accent=Color.FromArgb(127,194,250), Track=Color.FromArgb(42,52,70);
    readonly Action<IProgress<BootstrapProgress>,CancellationToken> download;
    readonly Label headline, summary, fileName, fileStats, totalStats, transfer, stage;
    readonly ProgressStrip totalBar, fileBar;
    readonly RoundButton primary, secondary;
    readonly NexusOrb orb;
    CancellationTokenSource cancel;
    bool running, closing, successful, started;
    int generation;

    public BootstrapForm(Action<IProgress<BootstrapProgress>,CancellationToken> download) {
        if(download==null) throw new ArgumentNullException("download");
        this.download=download;
        Text="JARVIS Nexus — первый запуск";
        StartPosition=FormStartPosition.CenterScreen; FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false; MinimizeBox=false; ShowInTaskbar=true; AutoScaleMode=AutoScaleMode.Dpi;
        BackColor=Canvas; ForeColor=TextColor; Font=new Font("Segoe UI",10f);
        ClientSize=new Size(560,496);
        orb=new NexusOrb { Location=new Point(232,20), Size=new Size(96,96) }; Controls.Add(orb);
        headline=MakeLabel("Подготовим JARVIS",24,124,512,43,22f,TextColor,true,ContentAlignment.MiddleCenter);
        summary=MakeLabel("Один раз загрузим модели для работы без интернета.",20,170,520,40,10f,Muted,false,ContentAlignment.TopCenter);
        stage=MakeLabel("Подготовка к загрузке…",36,219,488,32,11f,TextColor,true,ContentAlignment.MiddleLeft);
        fileName=MakeLabel("Файл",36,260,488,23,10f,TextColor,true,ContentAlignment.MiddleLeft);
        fileBar=new ProgressStrip {Location=new Point(36,288),Size=new Size(488,8)}; Controls.Add(fileBar);
        fileStats=MakeLabel("—",36,303,488,26,9f,Muted,false,ContentAlignment.MiddleLeft);
        totalBar=new ProgressStrip {Location=new Point(36,348),Size=new Size(488,10)}; Controls.Add(totalBar);
        totalStats=MakeLabel("Всего: —",36,363,488,25,10f,TextColor,true,ContentAlignment.MiddleLeft);
        transfer=MakeLabel("Скорость и оставшееся время появятся здесь.",36,392,488,26,9f,Muted,false,ContentAlignment.MiddleLeft);
        secondary=new RoundButton("Отмена",false){Location=new Point(36,440),Size=new Size(154,40)}; Controls.Add(secondary);
        primary=new RoundButton("Повторить",true){Location=new Point(332,440),Size=new Size(192,40),Enabled=false}; Controls.Add(primary);
        secondary.Click+=delegate {RequestCancel();};
        primary.Click+=delegate {if(successful) {DialogResult=DialogResult.OK; Close();} else if(!running) BeginDownload();};
        Shown+=delegate {if(!started) {started=true; BeginDownload();}};
        FormClosing+=delegate(object sender,FormClosingEventArgs e) {if(running){e.Cancel=true; closing=true; RequestCancel();}};
    }
    Label MakeLabel(string text,int x,int y,int w,int h,float size,Color color,bool bold,ContentAlignment align) {
        Label l=new Label { Text=text, Location=new Point(x,y),Size=new Size(w,h),Font=new Font("Segoe UI",size,bold?FontStyle.Bold:FontStyle.Regular),ForeColor=color,TextAlign=align,AutoEllipsis=true,BackColor=Canvas,UseMnemonic=false};
        Controls.Add(l); return l;
    }
    void BeginDownload() {
        if(running) return;
        running=true; closing=false; successful=false; int g=++generation;
        cancel=new CancellationTokenSource(); CancellationToken token=cancel.Token;
        primary.Enabled=false; primary.Text="Повторить"; secondary.Text="Отмена"; secondary.Enabled=true;
        headline.Text="Подготовим JARVIS"; summary.Text="Один раз загрузим модели для работы без интернета.";
        stage.Text="Подготовка к загрузке…"; fileName.Text="Файл"; fileStats.Text="—"; totalStats.Text="Всего: —"; transfer.Text="Скорость и оставшееся время появятся здесь.";
        fileBar.SetValue(0,0); totalBar.SetValue(0,0);
        SynchronizationContext ui=SynchronizationContext.Current;
        if(ui==null) ui=new WindowsFormsSynchronizationContext();
        IProgress<BootstrapProgress> progress=new UiProgress(ui,delegate(BootstrapProgress p){if(running && g==generation && !token.IsCancellationRequested && !IsDisposed) ApplyProgress(p);});
        Task.Run(delegate { download(progress,token); token.ThrowIfCancellationRequested(); }).ContinueWith(delegate(Task t) {
            // Observe fault before UI dispatch and never display raw exceptions (paths/URL/tokens).
            bool failed=t.IsFaulted; if(failed) {Exception observed=t.Exception;}
            ui.Post(delegate(object _) {if(IsDisposed || g!=generation)return; Complete(failed,token.IsCancellationRequested||t.IsCanceled);},null);
        });
    }
    sealed class UiProgress : IProgress<BootstrapProgress> {
        readonly SynchronizationContext ui; readonly Action<BootstrapProgress> apply;
        BootstrapProgress latest; int pending;
        public UiProgress(SynchronizationContext u,Action<BootstrapProgress> a){ui=u;apply=a;}
        public void Report(BootstrapProgress p) {
            if(p==null)return;
            BootstrapProgress snapshot=new BootstrapProgress {Filename=p.Filename,Status=p.Status,FileIndex=p.FileIndex,FileCount=p.FileCount,FileBytes=p.FileBytes,FileTotal=p.FileTotal,TotalBytes=p.TotalBytes,TotalExpected=p.TotalExpected,BytesPerSecond=p.BytesPerSecond};
            Interlocked.Exchange(ref latest,snapshot);
            if(Interlocked.Exchange(ref pending,1)==0) ui.Post(Drain,null);
        }
        void Drain(object unused) {
            Interlocked.Exchange(ref pending,0); BootstrapProgress p=Interlocked.Exchange(ref latest,null);
            if(p!=null) apply(p);
        }
    }
    void RequestCancel() {
        if(!running) {DialogResult=DialogResult.Cancel; Close();return;}
        if(cancel==null || cancel.IsCancellationRequested)return;
        cancel.Cancel(); secondary.Enabled=false; stage.Text="Останавливаем безопасно…";
    }
    void Complete(bool failed,bool canceled) {
        running=false; if(cancel!=null){cancel.Dispose();cancel=null;}
        if(canceled || closing) {DialogResult=DialogResult.Cancel;Close();return;}
        secondary.Enabled=true;
        if(failed) {
            headline.Text="Не удалось завершить"; summary.Text="Проверьте интернет и свободное место, затем повторите.";
            stage.Text="Загрузка или проверка прервалась";
            transfer.Text="Готовые проверенные файлы могут быть использованы повторно.";
            primary.Enabled=true; primary.Text="Повторить"; secondary.Text="Закрыть"; return;
        }
        successful=true; headline.Text="Всё готово"; summary.Text="Модели загружены и проверены. JARVIS готов к запуску.";
        stage.Text="Проверка завершена"; fileName.Text="Модели готовы"; fileStats.Text="100%";
        totalBar.SetValue(1,1);fileBar.SetValue(1,1);totalStats.Text="Всего: 100%";transfer.Text="Инициализация завершена.";
        primary.Enabled=true; primary.Text="Запустить JARVIS";secondary.Text="Закрыть";
    }
    static string SafeName(string input) {
        if(String.IsNullOrWhiteSpace(input)) return "Модель";
        string name=input.Trim();
        if(name.Length>96 || name.IndexOfAny(new[]{'/', '\\',':','\r','\n','\t'})>=0) return "Модель";
        foreach(char ch in name) if(Char.IsControl(ch) || Char.GetUnicodeCategory(ch)==UnicodeCategory.Format) return "Модель";
        return name;
    }
    static string SafeStage(string value) {
        if(value=="Проверка" || value=="Проверка SHA-256" || value=="Проверяем файлы" || value=="Проверяем целостность")return "Проверяем целостность файлов…";
        if(value=="Подготовка")return "Подготовка к загрузке…";
        return "Загружаем компоненты";
    }
    static string Units(long value) {
        value=Math.Max(0,value);
        return value>=1073741824L ? (value/1073741824d).ToString("0.00",CultureInfo.CurrentCulture)+" ГБ" : (value/1048576d).ToString("0.0",CultureInfo.CurrentCulture)+" МБ";
    }
    static string Amount(long done,long expected) {
        done=Math.Max(0,done); if(expected<=0)return Units(done)+" / —";
        done=Math.Min(done,expected); return Units(done)+" / "+Units(expected)+"  ·  "+Math.Floor(100d*done/expected).ToString("0",CultureInfo.CurrentCulture)+"%";
    }
    static string SpeedEta(double speed,long done,long expected) {
        if(Double.IsNaN(speed)||Double.IsInfinity(speed)||speed<1)return "Скорость: —  ·  Осталось: —";
        string rate=(speed/1048576d).ToString("0.00",CultureInfo.CurrentCulture)+" МБ/с";
        if(expected<=0)return "Скорость: "+rate+"  ·  Осталось: —";
        double seconds=Math.Max(0d,(double)expected-Math.Max(0,done))/speed;
        string eta=seconds>86400?"больше суток":seconds>=3600?String.Format("{0} ч {1} мин",(int)(seconds/3600),(int)(seconds%3600/60)):seconds>=60?String.Format("{0} мин {1} с",(int)(seconds/60),(int)(seconds%60)):String.Format("{0} с",(int)Math.Ceiling(seconds));
        return "Скорость: "+rate+"  ·  Осталось: "+eta;
    }
    internal void ApplyProgress(BootstrapProgress p) {
        stage.Text=SafeStage(p.Status);
        string count=p.FileCount>0&&p.FileIndex>0&&p.FileIndex<=p.FileCount?String.Format("{0}/{1}  ·  ",p.FileIndex,p.FileCount):"";
        fileName.Text=count+SafeName(p.Filename);
        fileStats.Text=Amount(p.FileBytes,p.FileTotal);
        totalStats.Text="Всего: "+Amount(p.TotalBytes,p.TotalExpected);
        transfer.Text=SpeedEta(p.BytesPerSecond,p.TotalBytes,p.TotalExpected);
        fileBar.SetValue(p.FileBytes,p.FileTotal);totalBar.SetValue(p.TotalBytes,p.TotalExpected);
    }
    static GraphicsPath Rounded(Rectangle bounds,float radius) {
        GraphicsPath p=new GraphicsPath();float d=radius*2;
        p.AddArc(bounds.X,bounds.Y,d,d,180,90);p.AddArc(bounds.Right-d,bounds.Y,d,d,270,90);
        p.AddArc(bounds.Right-d,bounds.Bottom-d,d,d,0,90);p.AddArc(bounds.X,bounds.Bottom-d,d,d,90,90);p.CloseFigure();return p;
    }
    sealed class ProgressStrip:Control {
        double fraction;
        public ProgressStrip(){SetStyle(ControlStyles.UserPaint|ControlStyles.OptimizedDoubleBuffer|ControlStyles.AllPaintingInWmPaint,true);}
        public void SetValue(long done,long expected) {fraction=expected<=0 ? 0d : Math.Max(0d,Math.Min(1d,(double)done/expected));Invalidate();}
        protected override void OnPaint(PaintEventArgs e) {
            Graphics g=e.Graphics;g.Clear(Canvas);g.SmoothingMode=SmoothingMode.AntiAlias;
            Rectangle r=new Rectangle(0,0,Width-1,Height-1);
            if(r.Width<=0||r.Height<=0)return;
            using(GraphicsPath path=Rounded(r,Math.Max(1f,r.Height/2f)))using(SolidBrush brush=new SolidBrush(Track))g.FillPath(brush,path);
            int width=(int)Math.Round(r.Width*fraction); if(width<=0)return;
            Rectangle fill=new Rectangle(0,0,width,r.Height);
            using(GraphicsPath path=Rounded(fill,Math.Min(width,r.Height)/2f))using(LinearGradientBrush brush=new LinearGradientBrush(fill,Color.FromArgb(112,157,245),Color.FromArgb(105,222,220),0f))g.FillPath(brush,path);
        }
    }
    sealed class RoundButton:Button {
        bool hover,down; readonly bool primary;
        public RoundButton(string text,bool p){Text=text;primary=p;FlatStyle=FlatStyle.Flat;FlatAppearance.BorderSize=0;Cursor=Cursors.Hand;SetStyle(ControlStyles.UserPaint|ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer,true);}
        protected override void OnMouseEnter(EventArgs e){hover=true;Invalidate();base.OnMouseEnter(e);}
        protected override void OnMouseLeave(EventArgs e){hover=false;down=false;Invalidate();base.OnMouseLeave(e);}
        protected override void OnMouseDown(MouseEventArgs e){down=true;Invalidate();base.OnMouseDown(e);}
        protected override void OnMouseUp(MouseEventArgs e){down=false;Invalidate();base.OnMouseUp(e);}
        protected override void OnPaint(PaintEventArgs e){
            Graphics g=e.Graphics;g.Clear(Canvas);g.SmoothingMode=SmoothingMode.AntiAlias;
            Rectangle r=new Rectangle(1,1,Width-3,Height-3);
            Color c=!Enabled?Track:primary?Accent:Surface;if(Enabled&&hover)c=ControlPaint.Light(c,.12f);if(Enabled&&down)c=ControlPaint.Dark(c,.1f);
            using(GraphicsPath path=Rounded(r,12f))using(SolidBrush b=new SolidBrush(c))g.FillPath(b,path);
            TextRenderer.DrawText(g,Text,Font,r,!Enabled?Muted:primary?Canvas:TextColor,TextFormatFlags.HorizontalCenter|TextFormatFlags.VerticalCenter|TextFormatFlags.EndEllipsis|TextFormatFlags.NoPrefix);
            if(Focused&&ShowFocusCues){Rectangle focus=Rectangle.Inflate(r,-5,-5);ControlPaint.DrawFocusRectangle(g,focus);}
        }
    }
    sealed class NexusOrb:Control {
        // First-party github-banner.svg character, with the mouth intentionally omitted.
        // Source colors/geometry: orb radial #f1f4ff -> #4a488c, echo rings,
        // asymmetric single wink. A tiny cached raster keeps paints inexpensive.
        static readonly Bitmap Body=BuildBody();
        public NexusOrb(){SetStyle(ControlStyles.UserPaint|ControlStyles.OptimizedDoubleBuffer|ControlStyles.AllPaintingInWmPaint,true);}
        static Color Interpolate(Color a,Color b,double f){
            f=Math.Max(0,Math.Min(1,f));
            return Color.FromArgb((int)Math.Round(a.R+(b.R-a.R)*f),(int)Math.Round(a.G+(b.G-a.G)*f),(int)Math.Round(a.B+(b.B-a.B)*f));
        }
        static Bitmap BuildBody(){
            const int size=204; Bitmap bmp=new Bitmap(size,size,System.Drawing.Imaging.PixelFormat.Format32bppArgb);
            double[] stops={0,.24,.55,.82,1};
            Color[] colors={Color.FromArgb(241,244,255),Color.FromArgb(201,219,255),Color.FromArgb(141,168,236),Color.FromArgb(116,106,201),Color.FromArgb(74,72,140)};
            for(int y=0;y<size;y++)for(int x=0;x<size;x++){
                double px=(x+.5)/size,py=(y+.5)/size;
                double radial=Math.Sqrt((px-.5)*(px-.5)+(py-.5)*(py-.5));
                int alpha=(int)Math.Round(255*Math.Max(0,Math.Min(1,(.5-radial)*size+.5)));
                if(alpha==0)continue;
                double dx=px-.28,dy=py-.20,d=Math.Min(1,Math.Sqrt(dx*dx+dy*dy)/.92);
                int k=0;while(k<stops.Length-2&&d>stops[k+1])k++;
                Color c=Interpolate(colors[k],colors[k+1],(d-stops[k])/(stops[k+1]-stops[k]));
                double sheen=Math.Min(1,Math.Sqrt(dx*dx+dy*dy)/.85);
                if(sheen<.48)c=Interpolate(c,Color.White,.42*(1-sheen/.48));
                else c=Interpolate(c,Color.FromArgb(181,163,255),.08*(sheen-.48)/.52);
                bmp.SetPixel(x,y,Color.FromArgb(alpha,c));
            }
            return bmp;
        }
        protected override void OnPaint(PaintEventArgs e){
            Graphics g=e.Graphics;g.Clear(Canvas);g.SmoothingMode=SmoothingMode.AntiAlias;
            g.InterpolationMode=InterpolationMode.HighQualityBicubic;
            float s=Math.Min(Width,Height)/96f;g.ScaleTransform(s,s);g.TranslateTransform(48,44);g.ScaleTransform(.285f,.285f);
            for(int i=0;i<20;i++){
                float radius=166-i*3.4f;
                using(SolidBrush b=new SolidBrush(Color.FromArgb(i<7?2:3,122,137,234)))g.FillEllipse(b,1-radius,-4-radius,2*radius,2*radius);
            }
            for(int i=0;i<10;i++){
                float rx=156-i*5f,ry=25-i*1.2f;
                using(SolidBrush b=new SolidBrush(Color.FromArgb(8,7,9,17)))g.FillEllipse(b,8-rx,109-ry,rx*2,ry*2);
            }
            using(SolidBrush b=new SolidBrush(Color.FromArgb(22,119,139,216)))g.FillEllipse(b,-122,-103,218,218);
            using(SolidBrush b=new SolidBrush(Color.FromArgb(19,139,130,213)))g.FillEllipse(b,-106,-124,238,238);
            using(LinearGradientBrush b=new LinearGradientBrush(new Rectangle(-124,-124,248,248),Color.FromArgb(140,161,188,255),Color.FromArgb(90,193,163,254),45f))
            using(Pen p=new Pen(b,1.5f))g.DrawEllipse(p,-124,-124,248,248);
            using(Pen p=new Pen(Color.FromArgb(75,151,155,242),1f))g.DrawEllipse(p,-116,-109,224,224);
            g.DrawImage(Body,new Rectangle(-102,-102,204,204));
            using(Pen p=new Pen(Color.FromArgb(102,239,245,255),1.5f)){p.StartCap=LineCap.Round;p.EndCap=LineCap.Round;g.DrawArc(p,-100,-100,200,200,211,90);}
            using(SolidBrush b=new SolidBrush(Color.FromArgb(41,52,87)))using(GraphicsPath p=Rounded(new Rectangle(-27,-7,12,22),6f))g.FillPath(b,p);
            using(Pen p=new Pen(Color.FromArgb(41,52,87),6f)){p.StartCap=LineCap.Round;p.EndCap=LineCap.Round;g.DrawBezier(p,18,5,22.7f,-.35f,27.3f,-.35f,32,5);}
        }
    } 
}