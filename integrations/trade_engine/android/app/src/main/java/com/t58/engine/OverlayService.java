package com.t58.engine;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Base64;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;

/** Floating bubble: capture the screen, run the web engine on it, draw the levels over the chart. */
public class OverlayService extends Service {
    private static final int ONGOING = 1, STOPPED = 2;
    private static final String ACTION_SCAN = "com.t58.engine.SCAN", ACTION_STOP = "com.t58.engine.STOP";

    /** Read by the app screen to show Start or Stop. */
    static volatile boolean running = false;

    private final Handler main = new Handler(Looper.getMainLooper());
    private WindowManager windows;
    private MediaProjection projection;
    private VirtualDisplay display;
    private ImageReader reader;
    private WebView engine;
    private TextView bubble;
    private DrawView drawing;
    private LinearLayout panel;
    private View editor;
    private WindowManager.LayoutParams bubbleParams;
    private int width, height, dpi;
    private boolean ready, busy, auto, collapsed;
    private long autoMs = 15000;
    private int alertId = 100;

    /* choices made on the overlay, sent with the next scan */
    private String forcedTf = "", view = "";
    private Boolean news = null;
    private JSONObject crop = null;
    private JSONArray cal = null;
    private JSONObject lastResult = null;
    /** Which list is open in the panel: "", "instrument", "strategy" or "tracking". */
    private String picker = "";
    private int watching = 0, blindScans = 0;

    /* Follow the chart: while a drawing is up, watch a coarse copy of the screen. When you scroll,
       zoom or swipe, the drawing is taken down at once (it would no longer sit on the candles) and
       the chart is read again as soon as it stops moving, so lines and markers land back on it. */
    private int[] lastGrid = null;
    private int stableTicks = 0;
    private boolean moving = false, follow = true;
    private long quietUntil = 0, movingSince = 0;
    private static final int GRID_COLS = 27, GRID_ROWS = 48;
    private final Runnable motion = this::watchMotion;

    private final Runnable autoScan = new Runnable() {
        @Override
        public void run() {
            if (!auto) return;
            if (picker.isEmpty()) scan(); // do not pull a list away while you are choosing from it
            main.postDelayed(this, autoMs);
        }
    };
    private final Runnable timeout = () -> {
        if (busy) { finishScan(); Toast.makeText(this, "Scan timed out, try again", Toast.LENGTH_SHORT).show(); }
    };

    @Override
    public IBinder onBind(Intent intent) { return null; }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null) return START_NOT_STICKY;
        if (ACTION_STOP.equals(intent.getAction())) { stopSelf(); return START_NOT_STICKY; }
        if (ACTION_SCAN.equals(intent.getAction())) {
            if (projection == null) stopSelf();
            else main.postDelayed(this::scan, 600); // give the notification shade time to close
            return START_NOT_STICKY;
        }
        if (projection != null) return START_NOT_STICKY;
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        nm.createNotificationChannel(new NotificationChannel("run", "Scanner running", NotificationManager.IMPORTANCE_LOW));
        NotificationChannel setup = new NotificationChannel("setup", "Setup and price alerts", NotificationManager.IMPORTANCE_HIGH);
        setup.enableVibration(true);
        nm.createNotificationChannel(setup);
        Notification note = new Notification.Builder(this, "run").setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("T58 scanner is on").setContentText("Tap the bubble to scan. Long-press for auto watch.")
                .addAction(new Notification.Action.Builder(null, "Scan", service(ACTION_SCAN)).build())
                .addAction(new Notification.Action.Builder(null, "Stop", service(ACTION_STOP)).build())
                .build();
        if (Build.VERSION.SDK_INT >= 29) startForeground(ONGOING, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
        else startForeground(ONGOING, note);

        MediaProjectionManager m = (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
        projection = m.getMediaProjection(intent.getIntExtra("code", 0), (Intent) intent.getParcelableExtra("data"));
        if (projection == null) { stopSelf(); return START_NOT_STICKY; }
        projection.registerCallback(new MediaProjection.Callback() {
            @Override
            public void onStop() {
                // Android can end screen capture (for example when the phone locks). Say so instead of going quiet.
                NotificationManager n = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
                n.notify(STOPPED, new Notification.Builder(OverlayService.this, "setup").setSmallIcon(R.drawable.ic_stat)
                        .setContentTitle("T58 scanner stopped").setContentText("Alerts are off. Tap to start it again.")
                        .setContentIntent(openApp()).setAutoCancel(true).build());
                stopSelf();
            }
        }, main);

        windows = (WindowManager) getSystemService(WINDOW_SERVICE);
        measure();
        reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2);
        // Android 14 allows one virtual display per grant, so keep it and attach the surface only while scanning.
        display = projection.createVirtualDisplay("t58", width, height, dpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, null, null, null);
        createEngine();
        createBubble();
        running = true;
        return START_NOT_STICKY;
    }

    private PendingIntent service(String action) {
        return PendingIntent.getService(this, action.hashCode(), new Intent(this, OverlayService.class).setAction(action),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private PendingIntent openApp() {
        return PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE);
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        closeEditor();
        clear(); // drawings from the old orientation would sit in the wrong place
        cal = null;
    }

    @SuppressWarnings("deprecation")
    private void measure() {
        DisplayMetrics dm = new DisplayMetrics();
        windows.getDefaultDisplay().getRealMetrics(dm);
        width = dm.widthPixels;
        height = dm.heightPixels;
        dpi = dm.densityDpi;
    }

    private void createEngine() {
        engine = new WebView(this);
        WebSettings s = engine.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        engine.addJavascriptInterface(new Object() {
            @JavascriptInterface
            public void result(String json) { main.post(() -> show(json)); }

            @JavascriptInterface
            public void note(String text) { main.post(() -> Toast.makeText(OverlayService.this, text, Toast.LENGTH_LONG).show()); }
        }, "Android");
        engine.setWebViewClient(new android.webkit.WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) { ready = true; }
        });
        engine.loadUrl("file:///android_asset/web/engine.html");
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    private WindowManager.LayoutParams params(int w, int h, int extraFlags) {
        return new WindowManager.LayoutParams(w, h, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | extraFlags, PixelFormat.TRANSLUCENT);
    }

    private GradientDrawable shape(String fill, String stroke, int radius) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(Color.parseColor(fill));
        g.setCornerRadius(dp(radius));
        g.setStroke(dp(1), Color.parseColor(stroke));
        return g;
    }

    private void createBubble() {
        bubble = new TextView(this);
        bubble.setText("T58");
        bubble.setGravity(Gravity.CENTER);
        bubble.setTypeface(Typeface.DEFAULT_BOLD);
        bubble.setTextSize(13);
        bubble.setLetterSpacing(0.04f);
        bubble.setLineSpacing(0, 0.95f);
        bubble.setElevation(dp(10));
        paintBubble(ACCENT);
        bubbleParams = params(dp(60), dp(60), 0);
        bubbleParams.gravity = Gravity.TOP | Gravity.START;
        bubbleParams.x = dp(8);
        bubbleParams.y = height / 2;
        bubble.setOnTouchListener(new View.OnTouchListener() {
            float downX, downY;
            int startX, startY;
            boolean moved, held;
            final Runnable hold = () -> { held = true; toggleAuto(); };

            @Override
            public boolean onTouch(View v, MotionEvent e) {
                switch (e.getAction()) {
                    case MotionEvent.ACTION_DOWN:
                        downX = e.getRawX(); downY = e.getRawY();
                        startX = bubbleParams.x; startY = bubbleParams.y;
                        moved = false; held = false;
                        main.postDelayed(hold, 600);
                        return true;
                    case MotionEvent.ACTION_MOVE:
                        if (Math.abs(e.getRawX() - downX) > dp(8) || Math.abs(e.getRawY() - downY) > dp(8)) {
                            moved = true;
                            main.removeCallbacks(hold);
                        }
                        if (moved) {
                            bubbleParams.x = startX + (int) (e.getRawX() - downX);
                            bubbleParams.y = startY + (int) (e.getRawY() - downY);
                            windows.updateViewLayout(bubble, bubbleParams);
                        }
                        return true;
                    case MotionEvent.ACTION_UP:
                        main.removeCallbacks(hold);
                        if (!moved && !held) {
                            picker = "";
                            if (drawing != null || panel != null) clear(); else scan();
                        }
                        return true;
                    default:
                        main.removeCallbacks(hold);
                        return true;
                }
            }
        });
        windows.addView(bubble, bubbleParams);
    }

    private void paintBubble(String color) {
        bubble.setTextColor(Color.parseColor(color));
        GradientDrawable g = new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{Color.parseColor("#f5172247"), Color.parseColor("#f5060912")});
        g.setShape(GradientDrawable.OVAL);
        g.setStroke(dp(2), Color.parseColor(color));
        bubble.setBackground(g);
    }

    private void bubbleText() {
        bubble.setText((auto ? "AUTO" : "T58") + (watching > 0 ? "\n\uD83D\uDD14" + watching : ""));
    }

    private void toggleAuto() {
        auto = !auto;
        blindScans = 0;
        Toast.makeText(this, auto ? "Auto watch on: scanning every " + autoMs / 1000 + "s" : "Auto watch off", Toast.LENGTH_SHORT).show();
        bubbleText();
        main.removeCallbacks(autoScan);
        if (auto) main.post(autoScan);
    }

    private void clear() {
        stopMotionWatch();
        if (drawing != null) { windows.removeView(drawing); drawing = null; }
        if (panel != null) { windows.removeView(panel); panel = null; }
    }

    private void scan() {
        if (busy || !ready || editor != null) return;
        busy = true;
        clear();
        bubble.setVisibility(View.INVISIBLE); // keep our own UI out of the capture
        int oldW = width, oldH = height;
        measure();
        if (oldW != width || oldH != height) { // rotated
            reader.close();
            reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2);
            display.resize(width, height, dpi);
        }
        main.postDelayed(() -> {
            Image stale = reader.acquireLatestImage();
            if (stale != null) stale.close();
            display.setSurface(reader.getSurface());
            main.postDelayed(() -> grab(0), 350);
        }, 200);
        main.postDelayed(timeout, 8000);
    }

    private void grab(int tries) {
        if (!busy) return;
        Image image = reader.acquireLatestImage();
        if (image == null) {
            if (tries < 10) main.postDelayed(() -> grab(tries + 1), 150);
            return;
        }
        Image.Plane plane = image.getPlanes()[0];
        ByteBuffer buffer = plane.getBuffer();
        int rowWidth = plane.getRowStride() / plane.getPixelStride();
        Bitmap padded = Bitmap.createBitmap(rowWidth, height, Bitmap.Config.ARGB_8888);
        padded.copyPixelsFromBuffer(buffer);
        image.close();
        display.setSurface(null);
        Bitmap shot = Bitmap.createBitmap(padded, 0, 0, width, height);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        shot.compress(Bitmap.CompressFormat.PNG, 100, out);
        String data = "data:image/png;base64," + Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
        JSONObject o = new JSONObject();
        try {
            o.put("tf", forcedTf);
            o.put("view", view);
            if (news != null) o.put("news", news.booleanValue());
            if (crop != null) o.put("crop", crop);
            if (cal != null) o.put("cal", cal);
        } catch (Exception ignored) { }
        news = null; // applied once
        engine.evaluateJavascript("scan(" + JSONObject.quote(data) + "," + o + ")", null);
    }

    private void finishScan() {
        busy = false;
        main.removeCallbacks(timeout);
        if (display != null) display.setSurface(null);
        if (bubble != null) bubble.setVisibility(View.VISIBLE);
    }

    private void show(String json) {
        if (!busy) return; // a late answer after a timeout
        finishScan();
        try {
            JSONObject r = new JSONObject(json);
            lastResult = r;
            String verdict = r.getString("verdict");
            paintBubble(colorFor(verdict));
            autoMs = Math.max(10, r.optInt("interval", 15)) * 1000L;
            JSONArray events = r.optJSONArray("events");
            for (int i = 0; events != null && i < events.length(); i++) {
                JSONObject e = events.getJSONObject(i);
                alert(e.getString("title"), e.getString("body"));
            }
            watching = r.optInt("watching", watching);
            bubbleText();
            checkBlind(r);
            // In auto mode stay out of the way unless there is a setup.
            if (auto && verdict.equals("WAIT")) return;

            drawing = new DrawView(this, r.getJSONArray("shapes"));
            WindowManager.LayoutParams full = fullScreen(WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE);
            full.alpha = 0.8f; // Android 12+ lets touches pass through only at or below this opacity
            drawing.setAlpha(0f);
            windows.addView(drawing, full);
            drawing.animate().alpha(1f).setDuration(180).start();
            showPanel();
            follow = r.optBoolean("follow", true);
            if (follow) startMotionWatch();
        } catch (Exception e) {
            Toast.makeText(this, "Scan failed: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    /** Tracked entries are only checked while the right chart is on screen: say so if it is not. */
    private void checkBlind(JSONObject r) {
        boolean blind = r.has("mismatch") || !r.optBoolean("priced", false);
        if (!auto || watching == 0 || !blind) { blindScans = 0; return; }
        if (++blindScans == 4)
            alert("T58 cannot see your chart", "Alerts are paused. Put your " + r.optString("instrument", "") + " chart back on screen with the price axis showing.");
    }

    private static final String ACCENT = "#5ad1ff", UP = "#34d6a0", DOWN = "#ff6b81", AMBER = "#ffcb6b",
            TEXT = "#eaf0ff", MUTE = "#8e9cc0", SURFACE = "#12ffffff", EDGE = "#2c8ca5ff";

    private static String colorFor(String verdict) {
        return verdict.equals("LONG") ? UP : verdict.equals("SHORT") ? DOWN : ACCENT;
    }

    private WindowManager.LayoutParams fullScreen(int flags) {
        WindowManager.LayoutParams p = params(width, height, flags
                | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS);
        p.gravity = Gravity.TOP | Gravity.START;
        if (Build.VERSION.SDK_INT >= 28)
            p.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        return p;
    }

    private TextView label(String text, int size, String color) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(size);
        t.setTextColor(Color.parseColor(color));
        return t;
    }

    private void rescan() { picker = ""; clear(); main.postDelayed(this::scan, 120); }

    private void startMotionWatch() {
        main.removeCallbacks(motion);
        lastGrid = null; stableTicks = 0; moving = false;
        quietUntil = System.currentTimeMillis() + 900; // let the new drawing settle into the capture
        if (display != null && reader != null) display.setSurface(reader.getSurface());
        main.postDelayed(motion, 450);
    }

    private void stopMotionWatch() {
        main.removeCallbacks(motion);
        lastGrid = null; moving = false; stableTicks = 0;
        if (!busy && display != null) display.setSurface(null);
    }

    private void watchMotion() {
        if (busy || editor != null || (drawing == null && !moving)) return;
        long nowMs = System.currentTimeMillis();
        Image img = null;
        try { img = reader.acquireLatestImage(); } catch (Exception ignored) { }
        boolean still;
        if (img != null) {
            int[] g;
            try { g = grid(img, ownWindows()); } finally { img.close(); }
            if (lastGrid == null || nowMs <= quietUntil) { lastGrid = g; main.postDelayed(motion, 450); return; }
            int changed = 0, used = 0;
            for (int i = 0; i < g.length; i++) {
                if (g[i] < 0 || lastGrid[i] < 0) continue; // under T58's own panel or bubble
                used++;
                if (Math.abs(g[i] - lastGrid[i]) > 6) changed++;
            }
            lastGrid = g;
            still = changed <= Math.max(1, used) * 0.05;
            if (!still) {
                // the chart moved under the drawing: take it down now, read again once it stops
                if (!moving) movingSince = nowMs;
                moving = true; stableTicks = 0;
                if (drawing != null) { windows.removeView(drawing); drawing = null; }
            }
        } else {
            // no new frame means nothing on screen changed
            still = true;
        }
        if (moving && (still ? ++stableTicks >= 2 : nowMs - movingSince > 6000)) {
            // stopped moving (or keeps changing, e.g. a live video): read the chart again
            moving = false; lastGrid = null; stableTicks = 0;
            scan();
            return;
        }
        main.postDelayed(motion, 450);
    }

    /** Screen rectangles of T58's own windows (panel, bubble), left out of the motion check. */
    private int[][] ownWindows() {
        java.util.ArrayList<int[]> out = new java.util.ArrayList<>();
        for (View v : new View[]{panel, bubble}) {
            if (v == null || v.getVisibility() != View.VISIBLE || v.getWidth() == 0) continue;
            int[] at = new int[2];
            v.getLocationOnScreen(at);
            int pad = dp(6);
            out.add(new int[]{at[0] - pad, at[1] - pad, at[0] + v.getWidth() + pad, at[1] + v.getHeight() + pad});
        }
        return out.toArray(new int[0][]);
    }

    /** Average brightness of a coarse grid of screen cells (the status bar is skipped: its clock changes). */
    private int[] grid(Image img, int[][] skip) {
        Image.Plane pl = img.getPlanes()[0];
        ByteBuffer b = pl.getBuffer();
        int rs = pl.getRowStride(), ps = pl.getPixelStride(), top = (int) (height * 0.06), limit = b.limit();
        int[] g = new int[GRID_COLS * GRID_ROWS];
        for (int r = 0; r < GRID_ROWS; r++) for (int c = 0; c < GRID_COLS; c++) {
            int cx0 = c * width / GRID_COLS, cx1 = (c + 1) * width / GRID_COLS;
            int cy0 = top + r * (height - top) / GRID_ROWS, cy1 = top + (r + 1) * (height - top) / GRID_ROWS;
            boolean own = false;
            for (int[] k : skip) if (cx0 < k[2] && cx1 > k[0] && cy0 < k[3] && cy1 > k[1]) { own = true; break; }
            if (own) { g[r * GRID_COLS + c] = -1; continue; }
            int sum = 0, n = 0;
            for (int ky = 0; ky < 4; ky++) for (int kx = 0; kx < 4; kx++) {
                int x = (int) ((c + (kx + 0.5) / 4.0) * width / GRID_COLS);
                int y = top + (int) ((r + (ky + 0.5) / 4.0) * (height - top) / GRID_ROWS);
                int i = y * rs + x * ps;
                if (i < 0 || i + 2 >= limit) continue;
                sum += (b.get(i) & 0xff) * 3 + (b.get(i + 1) & 0xff) * 6 + (b.get(i + 2) & 0xff);
                n++;
            }
            g[r * GRID_COLS + c] = n == 0 ? 0 : sum / (n * 10);
        }
        return g;
    }

    /** Run a command in the engine, show what it says, then optionally read the chart again. */
    private void js(String call, boolean thenRescan) { js(call, thenRescan, null); }

    private void js(String call, boolean thenRescan, Runnable then) {
        engine.evaluateJavascript(call, v -> {
            if (v != null && !v.equals("null")) Toast.makeText(this, v.replace("\"", ""), Toast.LENGTH_SHORT).show();
            if (then != null) then.run();
            if (thenRescan) rescan();
        });
    }

    /** Arm an alert, start auto watch (price is only checked while T58 can see the chart) and redraw. */
    private void arm(String call) {
        engine.evaluateJavascript(call, v -> {
            String said = v == null ? "" : v.replace("\"", "");
            Toast.makeText(this, said, Toast.LENGTH_SHORT).show();
            if (!said.startsWith("Watching")) return;
            if (!auto) toggleAuto(); else rescan();
        });
    }

    private void redrawPanel() {
        if (panel != null) { windows.removeView(panel); panel = null; }
        showPanel();
    }

    private void open(String name) {
        picker = picker.equals(name) ? "" : name;
        collapsed = false;
        redrawPanel();
    }

    private void showPanel() {
        JSONObject r = lastResult;
        if (r == null) return;
        String verdict = r.optString("verdict", "WAIT");
        JSONObject bad = r.optJSONObject("mismatch");
        String tone = bad != null ? AMBER : colorFor(verdict);

        panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(14), dp(6), dp(14), dp(12));
        GradientDrawable card = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{Color.parseColor("#fc111a36"), Color.parseColor("#fc060912")});
        card.setCornerRadius(dp(22));
        card.setStroke(dp(1), Color.parseColor("#66" + tone.substring(1)));
        panel.setBackground(card);

        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.VERTICAL);
        View grip = new View(this);
        grip.setBackground(fill("#33ffffff", 3));
        LinearLayout.LayoutParams gp = new LinearLayout.LayoutParams(dp(36), dp(4));
        gp.gravity = Gravity.CENTER_HORIZONTAL;
        gp.bottomMargin = dp(6);
        head.addView(grip, gp);
        LinearLayout top = new LinearLayout(this);
        top.setGravity(Gravity.CENTER_VERTICAL);
        TextView title = label(bad != null ? "PAUSED" : verdict + (r.isNull("grade") || !r.has("grade") ? "" : " " + r.optString("grade")), 24, bad != null ? AMBER : verdict.equals("WAIT") ? AMBER : tone);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        top.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        String inst = r.optString("instrument", "");
        if (!inst.isEmpty()) top.addView(pill(inst + " ▾", picker.equals("instrument"), () -> open("instrument")));
        top.addView(pill(collapsed ? "▲" : "▼", false, () -> { collapsed = !collapsed; picker = ""; redrawPanel(); }));
        top.addView(pill("✕", false, () -> { picker = ""; clear(); }));
        head.addView(top);
        if (r.has("strategy")) {
            TextView sub = label("M" + r.optString("tf") + "  ·  " + r.optString("strategy"), 12, MUTE);
            sub.setSingleLine(true);
            head.addView(sub);
        }
        panel.addView(head);

        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        if (picker.equals("instrument")) instrumentList(body, r);
        else if (picker.equals("strategy")) strategyList(body, r);
        else if (picker.equals("tracking")) trackingList(body, r);
        else summary(body, r, bad);
        // never taller than a bit over half the screen: the chart stays visible and the rest scrolls
        final int most = (int) (height * 0.46);
        ScrollView inner = new ScrollView(this) {
            @Override
            protected void onMeasure(int w, int h) { super.onMeasure(w, View.MeasureSpec.makeMeasureSpec(most, View.MeasureSpec.AT_MOST)); }
        };
        inner.setVerticalScrollBarEnabled(false);
        inner.addView(body);
        panel.addView(inner);

        WindowManager.LayoutParams p = params(Math.min(width - dp(16), dp(520)), -2, 0);
        p.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        p.y = panelY;
        head.setOnTouchListener(new View.OnTouchListener() {
            float downY;
            int startY;

            @Override
            public boolean onTouch(View v, MotionEvent e) {
                if (e.getAction() == MotionEvent.ACTION_DOWN) { downY = e.getRawY(); startY = p.y; }
                else if (e.getAction() == MotionEvent.ACTION_MOVE && panel != null) {
                    panelY = p.y = Math.max(0, Math.min(height - dp(120), startY - (int) (e.getRawY() - downY)));
                    windows.updateViewLayout(panel, p);
                }
                return true;
            }
        });
        windows.addView(panel, p);
    }

    private void summary(LinearLayout body, JSONObject r, JSONObject bad) {
        JSONObject t = r.optJSONObject("ticket");
        JSONObject orb = r.optJSONObject("orb");
        if (t != null) {
            LinearLayout prices = new LinearLayout(this);
            prices.addView(price("ENTRY", t.optString("entry"), TEXT));
            prices.addView(price("STOP", t.optString("sl"), DOWN));
            prices.addView(price("TARGET", t.optString("tp"), UP));
            body.addView(prices);
        } else if (orb != null) {
            LinearLayout prices = new LinearLayout(this);
            prices.addView(price("BUY ABOVE", orb.optString("high"), UP));
            prices.addView(price("SELL BELOW", orb.optString("low"), DOWN));
            body.addView(prices);
        }

        if (bad != null) {
            body.addView(note(r.optString("reason"), AMBER));
            String suggest = bad.optString("suggest");
            if (!suggest.isEmpty()) body.addView(action("Switch to " + suggest, true,
                    () -> js("setInstrument(" + JSONObject.quote(suggest) + ")", true)));
            body.addView(action("This really is " + r.optString("instrument"), false,
                    () -> js("acceptInstrument(" + bad.optDouble("price") + ")", true)));
        } else if (t != null) {
            body.addView(action("🔔  Alert me at entry " + t.optString("entry"), true, () -> arm("armEntry()")));
        } else if (r.optBoolean("breakout")) {
            body.addView(action("🔔  Alert me on the breakout", true, () -> arm("armBreakout()")));
        }
        JSONArray setups = r.optJSONArray("setups");
        if (setups != null && setups.length() > 0) {
            StringBuilder also = new StringBuilder("Also on this chart: ");
            for (int i = 0; i < setups.length(); i++) {
                JSONObject x = setups.optJSONObject(i);
                also.append(i > 0 ? ", " : "").append(x.optString("name")).append(x.optInt("dir") == 1 ? " long" : " short")
                        .append("WAIT".equals(x.optString("verdict")) ? " (on watch)" : "");
            }
            body.addView(note(also.toString(), ACCENT));
            body.addView(action("Alert me on all of them", false, () -> arm("armAll()")));
        }

        if (!collapsed) {
            if (t != null) body.addView(line(t.optString("size") + " · risk $" + t.optInt("risk") + " · 1:" + t.optString("rr")
                    + " · last " + r.optString("lastPrice") + (r.optBoolean("manual") ? " (your price taps)" : ""), 12, MUTE));
            if (bad == null) body.addView(line(r.optString("reason"), 13, TEXT));
            if (!r.isNull("change") && !r.optString("change").isEmpty()) body.addView(line("↺ " + r.optString("change"), 13, AMBER));
            JSONObject mem = r.optJSONObject("memory");
            if (mem != null) {
                String n = mem.optString("note");
                if (!n.isEmpty()) body.addView(line(n, 12, ACCENT));
                else if (!"screen".equals(mem.optString("mode")))
                    body.addView(line(mem.optInt("onScreen") + " candles on screen · " + mem.optInt("candles") + " remembered", 11, MUTE));
            }
            if (!r.isNull("stop") && !r.optString("stop").isEmpty()) body.addView(line(r.optString("stop"), 13, DOWN));
            if (bad == null && r.has("priced") && !r.optBoolean("priced"))
                body.addView(line("Price labels not readable. Show the price axis, or tap Prices.", 13, ACCENT));
        }

        int count = r.optInt("watching");
        if (count > 0) body.addView(action("Tracking " + count + (count == 1 ? " alert" : " alerts") + (auto ? "" : " · auto watch is OFF") + "  ›",
                false, () -> open("tracking")));

        LinearLayout frames = new LinearLayout(this);
        frames.setPadding(dp(3), dp(3), dp(3), dp(3));
        frames.setBackground(shape(SURFACE, EDGE, 13));
        String current = r.optString("tf");
        for (String tf : new String[]{"1", "3", "5", "15", "30", "240"}) {
            TextView c = label(tf.equals("240") ? "H4" : "M" + tf, 13, tf.equals(current) ? TEXT : MUTE);
            c.setGravity(Gravity.CENTER);
            c.setPadding(0, dp(9), 0, dp(9));
            if (tf.equals(current)) c.setBackground(shape("#2e5ad1ff", "#805ad1ff", 10));
            c.setOnClickListener(v -> { forcedTf = tf; rescan(); });
            frames.addView(c, new LinearLayout.LayoutParams(0, -2, 1));
        }
        LinearLayout.LayoutParams fp = new LinearLayout.LayoutParams(-1, -2);
        fp.topMargin = dp(10);
        body.addView(frames, fp);

        LinearLayout row = new LinearLayout(this);
        row.addView(pill("Strategies", false, () -> open("strategy")));
        boolean clearNews = r.optBoolean("newsClear");
        row.addView(pill(clearNews ? "News ✓" : "News clear?", clearNews, () -> { news = !clearNews; rescan(); }));
        boolean full = "full".equals(r.optString("view"));
        row.addView(pill("All layers", full, () -> { view = full ? "clean" : "full"; rescan(); }));
        row.addView(pill("Area", false, this::pickArea));
        row.addView(pill("Prices", false, this::pickPrices));
        if (t != null) row.addView(pill("Log trade", false, () -> js("logTrade()", false)));
        row.addView(pill("Test alert", false, () -> js("testAlert()", false, () -> alert("T58 test alert", "Entry alerts will look like this."))));
        boolean followOn = r.optBoolean("follow", true);
        row.addView(pill("Follow chart", followOn, () -> js("setFollow(" + !followOn + ")", true)));
        row.addView(pill("Fresh read", false, () -> js("forget()", true)));
        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        scroll.addView(row);
        body.addView(scroll);
    }

    private void instrumentList(LinearLayout body, JSONObject r) {
        body.addView(line("Which market is on your chart?", 13, MUTE));
        JSONArray all = r.optJSONArray("instruments");
        LinearLayout row = null;
        for (int i = 0; all != null && i < all.length(); i++) {
            if (i % 4 == 0) { row = new LinearLayout(this); body.addView(row); }
            String id = all.optString(i);
            TextView c = pill(id, id.equals(r.optString("instrument")), () -> js("setInstrument(" + JSONObject.quote(id) + ")", true));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(46), 1);
            lp.setMargins(dp(2), dp(6), dp(2), 0);
            row.addView(c, lp);
        }
        for (int k = all == null ? 0 : all.length(); row != null && k % 4 != 0; k++) row.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1));
    }

    private void strategyList(LinearLayout body, JSONObject r) {
        body.addView(line("Tap a name to show it. Turn on 🔔 to be alerted on it as well.", 13, MUTE));
        JSONArray all = r.optJSONArray("allStrategies");
        for (int i = 0; all != null && i < all.length(); i++) {
            JSONObject s = all.optJSONObject(i);
            String id = s.optString("id");
            boolean on = s.optBoolean("on"), watch = s.optBoolean("watch");
            LinearLayout row = new LinearLayout(this);
            row.setGravity(Gravity.CENTER_VERTICAL);
            TextView name = pill(s.optString("name"), on, () -> js("useStrategy(" + JSONObject.quote(id) + ")", true));
            name.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
            LinearLayout.LayoutParams np = new LinearLayout.LayoutParams(0, dp(46), 1);
            np.setMargins(0, dp(6), dp(6), 0);
            row.addView(name, np);
            TextView bell = pill(on ? "Showing" : watch ? "🔔 On" : "🔔 Off", on || watch, () -> {
                if (on) return;
                // stay in this list: change the setting, then update the row
                js("toggleWatch(" + JSONObject.quote(id) + ")", false, () -> {
                    try { s.put("watch", !watch); } catch (Exception ignored) { }
                    redrawPanel();
                });
            });
            row.addView(bell, new LinearLayout.LayoutParams(dp(92), dp(46)));
            ((LinearLayout.LayoutParams) bell.getLayoutParams()).topMargin = dp(6);
            body.addView(row);
        }
        body.addView(action("Done", true, this::rescan));
    }

    private void trackingList(LinearLayout body, JSONObject r) {
        body.addView(line("Alerts go to: " + r.optString("channels"), 12, MUTE));
        JSONArray all = r.optJSONArray("watches");
        for (int i = 0; all != null && i < all.length(); i++) {
            JSONObject w = all.optJSONObject(i);
            LinearLayout row = new LinearLayout(this);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(12), dp(6), dp(4), dp(10));
            row.setBackground(shape(SURFACE, EDGE, 12));
            row.addView(label(w.optString("text") + (w.optBoolean("open") ? "\nIn trade" : "\nWaiting for entry"), 13, TEXT), new LinearLayout.LayoutParams(0, -2, 1));
            row.addView(pill("✕", false, () -> js("untrack(" + JSONObject.quote(w.optString("id")) + ")", true)));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
            lp.topMargin = dp(6);
            body.addView(row, lp);
        }
        body.addView(action("Stop all alerts", false, () -> js("untrack('')", true)));
        body.addView(action("Back", false, () -> open("tracking")));
    }

    private int panelY = 0;

    private GradientDrawable fill(String color, int radius) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(Color.parseColor(color));
        g.setCornerRadius(dp(radius));
        return g;
    }

    private View price(String name, String value, String color) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(dp(4), dp(7), dp(4), dp(7));
        box.setBackground(shape(SURFACE, EDGE, 12));
        TextView n = label(name, 9, MUTE);
        n.setLetterSpacing(0.14f);
        box.addView(n);
        TextView v = label(value, 18, color);
        v.setTypeface(Typeface.create(Typeface.MONOSPACE, Typeface.BOLD));
        box.addView(v);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1);
        lp.setMargins(dp(2), dp(8), dp(2), dp(2));
        box.setLayoutParams(lp);
        return box;
    }

    private TextView line(String text, int size, String color) {
        TextView t = label(text, size, color);
        t.setPadding(0, dp(6), 0, 0);
        return t;
    }

    private TextView note(String text, String color) {
        TextView t = label(text, 13, color);
        t.setPadding(dp(12), dp(8), dp(12), dp(8));
        t.setBackground(shape("#14" + color.substring(1), "#55" + color.substring(1), 12));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(8);
        t.setLayoutParams(lp);
        return t;
    }

    /** Full-width button: gradient for the main thing to do, quiet for the rest. */
    private TextView action(String text, boolean primary, Runnable run) {
        TextView t = label(text, 15, primary ? "#030716" : TEXT);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setGravity(Gravity.CENTER);
        t.setPadding(dp(12), dp(13), dp(12), dp(13));
        if (primary) {
            GradientDrawable g = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
                    new int[]{Color.parseColor("#5ad1ff"), Color.parseColor("#6f86ff"), Color.parseColor("#a78bfa")});
            g.setCornerRadius(dp(14));
            t.setBackground(g);
        } else t.setBackground(shape(SURFACE, EDGE, 14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(8);
        t.setLayoutParams(lp);
        t.setOnClickListener(v -> run.run());
        return t;
    }

    private TextView pill(String text, boolean on, Runnable run) {
        TextView t = chip(text, run);
        if (on) t.setBackground(shape("#2e5ad1ff", "#805ad1ff", 12));
        return t;
    }

    private TextView chip(String text, Runnable action) {
        TextView t = label(text, 14, TEXT);
        t.setPadding(dp(13), dp(9), dp(13), dp(9));
        t.setMinWidth(dp(42));
        t.setGravity(Gravity.CENTER);
        t.setBackground(shape(SURFACE, EDGE, 12));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
        lp.setMargins(0, dp(8), dp(6), 0);
        t.setLayoutParams(lp);
        t.setOnClickListener(v -> action.run());
        return t;
    }

    private void closeEditor() {
        if (editor != null) { windows.removeView(editor); editor = null; }
    }

    private void openEditor(View v) {
        clear();
        closeEditor();
        editor = v;
        bubble.setVisibility(View.INVISIBLE);
        windows.addView(editor, fullScreen(0));
    }

    private void doneEditing(boolean rescan) {
        closeEditor();
        bubble.setVisibility(View.VISIBLE);
        if (rescan) main.postDelayed(this::scan, 150);
    }

    /** Drag a box around the candles so menus and other apps' buttons are ignored. */
    private void pickArea() {
        final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        View v = new View(this) {
            float x0, y0, x1, y1;
            final int[] at = new int[2];

            @Override
            protected void onDraw(Canvas c) {
                getLocationOnScreen(at);
                c.drawColor(Color.argb(90, 0, 0, 0));
                paint.setStyle(Paint.Style.FILL);
                paint.setColor(Color.WHITE);
                paint.setTextSize(dp(15));
                paint.setTextAlign(Paint.Align.CENTER);
                c.drawText("Drag a box around the candles only", getWidth() / 2f, dp(80), paint);
                c.drawText("Leave the price labels outside. Tap to cancel.", getWidth() / 2f, dp(104), paint);
                paint.setStyle(Paint.Style.STROKE);
                paint.setStrokeWidth(dp(2));
                paint.setColor(Color.parseColor("#5ad1ff"));
                c.drawRect(Math.min(x0, x1) - at[0], Math.min(y0, y1) - at[1], Math.max(x0, x1) - at[0], Math.max(y0, y1) - at[1], paint);
            }

            @Override
            public boolean onTouchEvent(MotionEvent e) {
                if (e.getAction() == MotionEvent.ACTION_DOWN) { x0 = x1 = e.getRawX(); y0 = y1 = e.getRawY(); }
                else if (e.getAction() == MotionEvent.ACTION_MOVE) { x1 = e.getRawX(); y1 = e.getRawY(); }
                else if (e.getAction() == MotionEvent.ACTION_UP) {
                    float w = Math.abs(x1 - x0), h = Math.abs(y1 - y0);
                    if (w < width * 0.25f || h < height * 0.15f) { doneEditing(false); return true; }
                    try {
                        crop = new JSONObject().put("l", Math.max(0, Math.min(x0, x1) / width)).put("t", Math.max(0, Math.min(y0, y1) / height))
                                .put("r", Math.max(0, 1 - Math.max(x0, x1) / width)).put("b", Math.max(0, 1 - Math.max(y0, y1) / height));
                    } catch (Exception ignored) { }
                    doneEditing(true);
                }
                invalidate();
                return true;
            }
        };
        openEditor(v);
    }

    /** Fallback when the price axis cannot be read: tap two price lines and type their prices. */
    private void pickPrices() {
        final FrameLayout root = new FrameLayout(this);
        final JSONArray points = new JSONArray();
        final TextView hint = label("Tap a price line on the chart", 15, "#ffffff");
        hint.setBackground(shape("#f20a1021", "#5ad1ff", 12));
        hint.setPadding(dp(14), dp(10), dp(14), dp(10));
        root.addView(hint, new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.CENTER_HORIZONTAL));
        ((FrameLayout.LayoutParams) hint.getLayoutParams()).topMargin = dp(48);
        hint.setOnClickListener(v -> doneEditing(false));
        root.setOnTouchListener((v, e) -> {
            if (e.getAction() == MotionEvent.ACTION_UP && root.getChildCount() == 1) keypad(root, hint, points, e.getRawY());
            return true;
        });
        openEditor(root);
    }

    private void keypad(FrameLayout root, TextView hint, JSONArray points, float tapY) {
        final StringBuilder typed = new StringBuilder();
        final LinearLayout pad = new LinearLayout(this);
        pad.setOrientation(LinearLayout.VERTICAL);
        pad.setPadding(dp(14), dp(12), dp(14), dp(12));
        pad.setBackground(shape("#fa0a1021", "#23305a", 18));
        pad.setClickable(true);
        final TextView shown = label("Price at that line", 24, "#ffffff");
        shown.setGravity(Gravity.CENTER);
        pad.addView(shown);
        for (String[] keys : new String[][]{{"1", "2", "3"}, {"4", "5", "6"}, {"7", "8", "9"}, {".", "0", "⌫"}, {"Cancel", "OK"}}) {
            LinearLayout line = new LinearLayout(this);
            for (String key : keys) {
                TextView k = chip(key, () -> {
                    if (key.equals("Cancel")) { doneEditing(false); return; }
                    if (key.equals("OK")) {
                        try {
                            double value = Double.parseDouble(typed.toString());
                            points.put(new JSONObject().put("y", tapY).put("p", value));
                        } catch (Exception e) { return; }
                        root.removeView(pad);
                        if (points.length() < 2) { hint.setText("Now tap a second price line, far from the first"); return; }
                        JSONObject a = points.optJSONObject(0), b = points.optJSONObject(1);
                        // screen y grows downward, so the higher line must carry the higher price
                        if ((a.optDouble("p") - b.optDouble("p")) * (a.optDouble("y") - b.optDouble("y")) >= 0) {
                            Toast.makeText(this, "Those two do not fit. The upper line must have the higher price.", Toast.LENGTH_LONG).show();
                            doneEditing(false);
                            return;
                        }
                        cal = points;
                        doneEditing(true);
                        return;
                    }
                    if (key.equals("⌫")) { if (typed.length() > 0) typed.deleteCharAt(typed.length() - 1); }
                    else if (typed.length() < 12) typed.append(key);
                    shown.setText(typed.length() == 0 ? "Price at that line" : typed.toString());
                });
                k.setTextSize(18);
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(52), 1);
                lp.setMargins(dp(3), dp(6), dp(3), 0);
                line.addView(k, lp);
            }
            pad.addView(line);
        }
        root.addView(pad, new FrameLayout.LayoutParams(Math.min(width - dp(32), dp(340)), -2, Gravity.CENTER));
    }

    private void alert(String title, String text) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        nm.notify(alertId++, new Notification.Builder(this, "setup").setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title).setContentText(text).setStyle(new Notification.BigTextStyle().bigText(text))
                .setContentIntent(openApp()).setAutoCancel(true).build());
    }

    @Override
    public void onDestroy() {
        auto = false;
        running = false;
        main.removeCallbacksAndMessages(null);
        if (windows != null) {
            closeEditor();
            clear();
            if (bubble != null) windows.removeView(bubble);
        }
        if (display != null) display.release();
        if (reader != null) reader.close();
        if (projection != null) projection.stop();
        if (engine != null) engine.destroy();
        display = null;
        projection = null;
        super.onDestroy();
    }

    /** Draws the engine's display list, in screen-capture coordinates. */
    static class DrawView extends View {
        private final JSONArray shapes;
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final int[] origin = new int[2];

        DrawView(Context context, JSONArray shapes) {
            super(context);
            this.shapes = shapes;
        }

        private static float f(JSONObject o, String key) { return (float) o.optDouble(key, 0); }

        @Override
        protected void onDraw(Canvas canvas) {
            getLocationOnScreen(origin);
            canvas.translate(-origin[0], -origin[1]);
            for (int i = 0; i < shapes.length(); i++) {
                JSONObject s = shapes.optJSONObject(i);
                if (s == null) continue;
                paint.reset();
                paint.setAntiAlias(true);
                paint.setColor(Color.parseColor(s.optString("color", "#ffffff")));
                String kind = s.optString("k");
                if (kind.equals("rect")) {
                    paint.setAlpha((int) (255 * s.optDouble("alpha", 0.2)));
                    canvas.drawRect(f(s, "x"), f(s, "y"), f(s, "x") + f(s, "w"), f(s, "y") + f(s, "h"), paint);
                } else if (kind.equals("text")) {
                    paint.setTextSize(f(s, "size"));
                    paint.setTypeface(Typeface.DEFAULT_BOLD);
                    paint.setSubpixelText(true);
                    String align = s.optString("align");
                    paint.setTextAlign(align.equals("left") ? Paint.Align.LEFT : align.equals("right") ? Paint.Align.RIGHT : Paint.Align.CENTER);
                    // dark outline keeps labels readable over candles
                    int ink = paint.getColor();
                    paint.setStyle(Paint.Style.STROKE);
                    paint.setStrokeWidth(f(s, "size") * 0.24f);
                    paint.setStrokeJoin(Paint.Join.ROUND);
                    paint.setColor(Color.argb(220, 8, 10, 16));
                    canvas.drawText(s.optString("s"), f(s, "x"), f(s, "y"), paint);
                    paint.setStyle(Paint.Style.FILL);
                    paint.setColor(ink);
                    canvas.drawText(s.optString("s"), f(s, "x"), f(s, "y"), paint);
                } else if (kind.equals("panel")) {
                    // small rounded card (the call and the indicator readout, top-left of the chart)
                    paint.setAlpha((int) (255 * s.optDouble("alpha", 0.7)));
                    float r = f(s, "r");
                    canvas.drawRoundRect(new RectF(f(s, "x"), f(s, "y"), f(s, "x") + f(s, "w"), f(s, "y") + f(s, "h")), r, r, paint);
                } else if (kind.equals("tag")) {
                    float size = f(s, "size"), x = f(s, "x"), y = f(s, "y");
                    paint.setTextSize(size);
                    paint.setTypeface(Typeface.DEFAULT_BOLD);
                    paint.setTextAlign(Paint.Align.CENTER);
                    float w = paint.measureText(s.optString("s")) + size * 1.1f, h = size * 1.55f;
                    canvas.drawRoundRect(new RectF(x - w, y - h / 2, x, y + h / 2), h / 2, h / 2, paint);
                    paint.setColor(Color.parseColor("#0a0c12"));
                    canvas.drawText(s.optString("s"), x - w / 2, y - (paint.ascent() + paint.descent()) / 2, paint);
                } else if (kind.equals("arrow")) {
                    float u = f(s, "size"), x = f(s, "x"), y = f(s, "y");
                    int d = s.optInt("dir", 1);
                    Path a = new Path();
                    a.moveTo(x, y);
                    a.lineTo(x - u * 0.65f, y + d * u);
                    a.lineTo(x + u * 0.65f, y + d * u);
                    a.close();
                    canvas.drawPath(a, paint);
                } else {
                    float w = f(s, "w");
                    paint.setStyle(Paint.Style.STROKE);
                    paint.setStrokeWidth(w);
                    paint.setStrokeJoin(Paint.Join.ROUND);
                    paint.setStrokeCap(s.optBoolean("dash") ? Paint.Cap.BUTT : Paint.Cap.ROUND);
                    Path path = new Path();
                    if (kind.equals("line")) {
                        if (s.optBoolean("dash")) paint.setPathEffect(new DashPathEffect(new float[]{w * 4, w * 3}, 0));
                        path.moveTo(f(s, "x1"), f(s, "y1"));
                        path.lineTo(f(s, "x2"), f(s, "y2"));
                    } else {
                        JSONArray pts = s.optJSONArray("pts");
                        if (pts == null) continue;
                        for (int k = 0; k < pts.length(); k++) {
                            JSONArray p = pts.optJSONArray(k);
                            if (k == 0) path.moveTo((float) p.optDouble(0), (float) p.optDouble(1));
                            else path.lineTo((float) p.optDouble(0), (float) p.optDouble(1));
                        }
                    }
                    canvas.drawPath(path, paint);
                }
            }
        }
    }
}
