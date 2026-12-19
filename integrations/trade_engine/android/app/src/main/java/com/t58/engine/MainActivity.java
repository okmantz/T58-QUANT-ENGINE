package com.t58.engine;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.media.projection.MediaProjectionConfig;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.LinearLayout;
import android.widget.Toast;

public class MainActivity extends Activity {
    private static final int REQ_CAPTURE = 1, REQ_FILE = 2, REQ_NOTIFY = 3, REQ_FIRST = 4;
    private WebView web;
    private ValueCallback<Uri[]> fileCallback;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#04060d"));
        root.setFitsSystemWindows(true);
        getWindow().setStatusBarColor(Color.parseColor("#04060d"));
        getWindow().setNavigationBarColor(Color.parseColor("#04060d"));

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Object() {
            @JavascriptInterface
            public void notify(String title, String body) { runOnUiThread(() -> post(title, body)); }

            @JavascriptInterface
            public void startScanner() { runOnUiThread(() -> startFlow()); }

            @JavascriptInterface
            public void stopScanner() { runOnUiThread(() -> stopService(new Intent(MainActivity.this, OverlayService.class))); }

            @JavascriptInterface
            public boolean isScanning() { return OverlayService.running; }
        }, "AndroidApp");
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = callback;
                try {
                    startActivityForResult(params.createIntent(), REQ_FILE);
                } catch (Exception e) {
                    fileCallback = null;
                    return false;
                }
                return true;
            }
        });
        // links to PDFs, Google and TradingView open in the phone's browser
        s.setSupportMultipleWindows(false);
        web.setWebViewClient(new android.webkit.WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, android.webkit.WebResourceRequest request) {
                Uri url = request.getUrl();
                if ("file".equals(url.getScheme())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, url));
                } catch (Exception e) {
                    Toast.makeText(MainActivity.this, "No app can open this link", Toast.LENGTH_SHORT).show();
                }
                return true;
            }
        });
        web.loadUrl("file:///android_asset/web/index.html");
        root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(root);
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_FIRST);
    }

    private void post(String title, String body) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        nm.createNotificationChannel(new NotificationChannel("setup", "Setup and price alerts", NotificationManager.IMPORTANCE_HIGH));
        nm.notify(title.hashCode(), new Notification.Builder(this, "setup").setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title).setContentText(body).setAutoCancel(true).build());
    }

    @Override
    protected void onResume() {
        super.onResume();
        // the overlay may have added trades or changed settings while we were away
        if (web != null) web.evaluateJavascript("window.T58&&T58.refresh&&T58.refresh()", null);
    }

    private void startFlow() {
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "Allow 'Display over other apps', then tap Start again", Toast.LENGTH_LONG).show();
            startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())));
            return;
        }
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_NOTIFY);
            return;
        }
        askCapture();
    }

    private void askCapture() {
        MediaProjectionManager m = (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
        // On Android 14+ ask for the entire screen: a single-app capture would put the levels in the wrong place.
        Intent ask = Build.VERSION.SDK_INT >= 34
                ? m.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay())
                : m.createScreenCaptureIntent();
        startActivityForResult(ask, REQ_CAPTURE);
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        if (request == REQ_NOTIFY) askCapture();
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == REQ_FILE && fileCallback != null) {
            fileCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            fileCallback = null;
        } else if (request == REQ_CAPTURE && result == RESULT_OK) {
            Intent i = new Intent(this, OverlayService.class).putExtra("code", result).putExtra("data", data);
            startForegroundService(i);
            Toast.makeText(this, "Open your chart, then tap the T58 bubble", Toast.LENGTH_LONG).show();
            moveTaskToBack(true);
        }
    }
}
