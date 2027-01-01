/*
 * Source-only dedicated synthetic fixture. DO NOT launch until root authorizes
 * an owned real acceptance run. No input injection or screen reading.
 * Parent-owned redirected stdin/stdout, one bounded MOVE_OFFER line; no
 * commands, network, profile, file writes, keyboard contents or arbitrary IPC.
 * Host independently verifies process handle, exact window pin, artifact hash,
 * physical click proof, freshly attested geometry and one-shot controller.
 */
using System;
using System.Drawing;
using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

internal static class JarvisDesktopFixture
{
    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var form = new FixtureForm()) Application.Run(form);
    }
}

internal sealed class FixtureForm : Form
{
    readonly Label status = new Label();
    readonly Label target = new Label();
    readonly Button approve = new Button();
    readonly Button cancel = new Button();
    string nonce, digest;
    Point? marker;
    bool offered, consumed, cancelled, leftDown;
    static readonly Regex Hex32 = new Regex("^[0-9a-f]{32}$", RegexOptions.CultureInvariant);
    static readonly Regex Hex64 = new Regex("^[0-9a-f]{64}$", RegexOptions.CultureInvariant);
    public FixtureForm()
    {
        Text = "JARVIS — synthetic cursor fixture (test only)";
        ClientSize = new Size(620, 420);
        MinimumSize = Size; MaximumSize = Size;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        status.SetBounds(18, 15, 570, 48);
        status.Text = "Только тестовый MOVE. Нет кликов, клавиш или передачи данных.";
        target.SetBounds(18, 73, 570, 44);
        target.Text = "Ожидается одна заявка от локального родителя.";
        approve.SetBounds(18, 126, 275, 48);
        approve.Text = "Разрешить одно перемещение";
        approve.Enabled = false;
        cancel.SetBounds(310, 126, 165, 48);
        cancel.Text = "Отменить";
        Controls.Add(status); Controls.Add(target); Controls.Add(approve); Controls.Add(cancel);
        // MouseUp is not a stand-alone proof of a human click. The host must
        // require the matching non-injected physical click epoch from its
        // independent event-only monitor and exact owned fixture foreground.
        approve.MouseDown += (sender,e) => {
            leftDown = offered && !consumed && approve.Enabled && e.Button == MouseButtons.Left;
        };
        approve.MouseUp += (sender,e) => {
            bool valid = leftDown && e.Button == MouseButtons.Left &&
                         approve.ClientRectangle.Contains(e.Location);
            leftDown = false;
            if (valid) ConfirmOnce();
        };
        cancel.Click += (sender,e) => CancelOnce();
        Shown += (sender,e) => {
            Console.WriteLine("READY\t{0}\t{1}", System.Diagnostics.Process.GetCurrentProcess().Id,
                Handle.ToInt64().ToString("x",CultureInfo.InvariantCulture));
            Console.Out.Flush();
            var reader = new Thread(ReadOfferOnce) { IsBackground = true, Name = "fixture-owned-offer" };
            reader.Start();
        };
        FormClosing += (sender,e) => {
            CancelOnce();
        };
    }
    static string ReadBoundedLine()
    {
        var line = new StringBuilder();
        for (int i=0; i<256; i++)
        {
            int c=Console.In.Read();
            if(c<0)return null;
            if(c=='\n')return line.ToString().TrimEnd('\r');
            if(c<32 && c!='\t' && c!='\r')return null;
            line.Append((char)c);
        }
        return null; // oversized offer, no processing/retry
    }
    void ReadOfferOnce()
    {
        try
        {
            string raw=ReadBoundedLine();
            if(raw==null)return;
            string[] fields=raw.Split('\t');
            int x,y;
            if (fields.Length!=5 || fields[0]!="MOVE_OFFER" || !Hex32.IsMatch(fields[1]) ||
                !Hex64.IsMatch(fields[2]) || !Int32.TryParse(fields[3],NumberStyles.None,CultureInfo.InvariantCulture,out x) ||
                !Int32.TryParse(fields[4],NumberStyles.None,CultureInfo.InvariantCulture,out y) ||
                x<0 || y<0 || x>32767 || y>32767)return;
            BeginInvoke((Action)(() => Offer(fields[1],fields[2],x,y)));
        }
        catch (Exception) { /* no retry, no private error output */ }
    }
    void Offer(string n,string d,int x,int y)
    {
        if(offered || consumed || !ClientRectangle.Contains(x,y))return;
        // Marker must be on blank fixture canvas, not a button/control.
        foreach(Control control in Controls) if(control.Bounds.Contains(x,y))return;
        if(x<12 || y<12 || x>=ClientSize.Width-12 || y>=ClientSize.Height-12)return;
        nonce=n; digest=d; marker=new Point(x,y); offered=true;
        target.Text=String.Format(CultureInfo.InvariantCulture,
            "Одно перемещение курсора в точку окна: {0}, {1}.\nПодтвердите мышью, оставаясь в этом окне.",x,y);
        approve.Enabled=true; Invalidate();
    }
    void ConfirmOnce()
    {
        if(!offered || consumed)return;
        consumed=true; approve.Enabled=false;
        status.Text="Подтверждено локально. Хост проверит окно повторно.";
        Console.WriteLine("APPROVED\t{0}\t{1}",nonce,digest);
        Console.Out.Flush();
    }
    void CancelOnce()
    {
        if(cancelled)return;
        cancelled=true; consumed=true; approve.Enabled=false;
        Console.WriteLine("CANCELLED\t"+(nonce??""));
        Console.Out.Flush();
        status.Text="Отменено. Никаких действий.";
    }
    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        if(!marker.HasValue)return;
        Point p=marker.Value;
        using (var pen=new Pen(Color.Teal,2))
        {
            e.Graphics.DrawEllipse(pen,p.X-10,p.Y-10,20,20);
            e.Graphics.DrawLine(pen,p.X-15,p.Y,p.X+15,p.Y);
            e.Graphics.DrawLine(pen,p.X,p.Y-15,p.X,p.Y+15);
        }
    }
}
