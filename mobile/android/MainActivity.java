package io.github.cetpractice.mobile;

import android.app.Activity;
import android.content.Intent;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.*;
import android.widget.FrameLayout;
import android.widget.Toast;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import java.util.regex.*;
import org.json.*;

public final class MainActivity extends Activity {
    private static final String ORIGIN = "https://appassets.androidplatform.net/";
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final ExecutorService transfer = Executors.newSingleThreadExecutor();
    private WebView web;
    private SQLiteDatabase db;
    private Listening media;
    private int exportId;
    private String exportData;
    private boolean closed;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            media = new Listening(this);
            db = openOrCreateDatabase("study.db", MODE_PRIVATE, null);
            db.execSQL("CREATE TABLE IF NOT EXISTS records(k TEXT PRIMARY KEY, data TEXT NOT NULL)");
        } catch(Exception e) {
            Toast.makeText(this,"无法打开题库或本机记录，请检查可用空间",Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundColor(Color.rgb(245,244,239));
        web = new WebView(this);
        frame.addView(web,new FrameLayout.LayoutParams(-1,-1));
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            frame.setOnApplyWindowInsetsListener((v,ins) -> {
                android.graphics.Insets in = ins.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(in.left,in.top,in.right,in.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(frame);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
            | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        web.setWebViewClient(new Client());
        web.addJavascriptInterface(new Bridge(), "cetAndroid");
        web.loadUrl(ORIGIN+"index.html");
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::navigateBack);
        }
    }

    private static WebResourceResponse empty(int code) {
        return new WebResourceResponse("text/plain","UTF-8",code,"Not available",
            Collections.emptyMap(),new ByteArrayInputStream(new byte[0]));
    }

    private class Client extends WebViewClient {
        @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
            return !req.getUrl().toString().startsWith(ORIGIN+"index.html");
        }
        @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest req) {
            Uri uri = req.getUrl();
            String path = uri.getPath();
            if (!uri.toString().startsWith(ORIGIN) || path == null || path.contains("..") ||
                path.contains("\\") || !"GET".equals(req.getMethod())) return empty(403);
            try {
                if (path.matches("/sound/[a-f0-9]{64}\\.m4a")) {
                    Map<String,String> headers = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
                    headers.putAll(req.getRequestHeaders());
                    return audio(path.substring(7,71),headers.get("Range"));
                }
                String mime = path.endsWith(".js") ? "text/javascript" :
                    path.endsWith(".css") ? "text/css" : path.endsWith(".json") ? "application/json" :
                    path.endsWith(".html") ? "text/html" : path.endsWith(".svg") ? "image/svg+xml" :
                    path.endsWith(".png") ? "image/png" : path.endsWith(".webp") ? "image/webp" : "image/jpeg";
                InputStream stream = getAssets().open("site"+path);
                Map<String,String> headers = new HashMap<>();
                headers.put("Content-Security-Policy","default-src 'self'; script-src 'self' 'unsafe-inline'; "+
                    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; "+
                    "frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'");
                return new WebResourceResponse(mime,mime.startsWith("image/") ? null : "UTF-8",200,"OK",headers,stream);
            } catch(Exception ignored) { return empty(404); }
        }
    }

    private WebResourceResponse audio(String id,String range) throws IOException {
        File file = media.available(id);
        if (file == null) return empty(404);
        long length = file.length(), first=0, last=length-1;
        Map<String,String> headers = new HashMap<>();
        headers.put("Accept-Ranges","bytes");
        if (range != null) {
            Matcher m = Pattern.compile("bytes=(\\d*)-(\\d*)").matcher(range);
            if (!m.matches() || (m.group(1).isEmpty() && m.group(2).isEmpty())) return empty(416);
            if (m.group(1).isEmpty()) first = Math.max(0,length-Long.parseLong(m.group(2)));
            else {
                first=Long.parseLong(m.group(1));
                if (!m.group(2).isEmpty()) last=Math.min(last,Long.parseLong(m.group(2)));
            }
            if (first>last) return empty(416);
            headers.put("Content-Range","bytes "+first+"-"+last+"/"+length);
        }
        long count = last-first+1;
        headers.put("Content-Length",String.valueOf(count));
        FileInputStream input = new FileInputStream(file);
        input.getChannel().position(first);
        InputStream bounded = new FilterInputStream(input) {
            long left=count;
            @Override public int read(byte[] b,int off,int len) throws IOException {
                if (left<=0) return -1;
                int read=super.read(b,off,(int)Math.min(left,len));
                if (read>0) left-=read;
                return read;
            }
            @Override public int read() throws IOException {
                if (left<=0) return -1;
                int value=super.read();
                if(value>=0) left--;
                return value;
            }
        };
        return new WebResourceResponse("audio/mp4",null,range==null?200:206,
            range==null?"OK":"Partial Content",headers,bounded);
    }

    private void reply(int id,String error,Object result) {
        String js = "window.cetReply&&window.cetReply("+id+","+
            (error==null?"null":JSONObject.quote(error))+","+(result==null?"null":result.toString())+")";
        runOnUiThread(() -> {if (!closed && web!=null) web.evaluateJavascript(js,null);});
    }

    private JSONObject load() throws Exception {
        JSONObject data = new JSONObject();
        try (Cursor cursor=db.rawQuery("SELECT k,data FROM records",null)) {
            while (cursor.moveToNext()) data.put(cursor.getString(0),new JSONObject(cursor.getString(1)));
        }
        return data;
    }
    private void save(JSONObject patch) throws Exception {
        db.beginTransaction();
        try {
            for (Iterator<String> it=patch.keys();it.hasNext();) {
                String key=it.next();
                db.execSQL("INSERT OR REPLACE INTO records(k,data) VALUES(?,?)",
                    new Object[]{key,patch.getJSONObject(key).toString()});
            }
            db.setTransactionSuccessful();
        } finally {db.endTransaction();}
    }

    private final class Bridge {
        @JavascriptInterface public void postMessage(String message) {
            try {
                JSONObject req = new JSONObject(message);
                int id=req.getInt("id");
                String op=req.getString("op");
                ExecutorService pool = op.equals("download") ? transfer : worker;
                pool.execute(() -> {
                    try {
                        Object value=null;
                        switch(op) {
                            case "load": value=load(); break;
                            case "save": save(req.getJSONObject("payload")); break;
                            case "files": value=media.status(); break;
                            case "download": media.download(req.getString("payload")); break;
                            case "cancel": media.cancel(req.getString("payload")); break;
                            case "remove": media.remove(req.getString("payload")); break;
                            case "export":
                                JSONObject data=req.getJSONObject("payload");
                                runOnUiThread(() -> export(id,data));
                                return;
                            default: throw new IllegalArgumentException();
                        }
                        reply(id,null,value);
                    } catch(Exception ex) {
                        reply(id,op.equals("download") ? "听力下载中断，请检查网络和空间后重试" : "本机操作失败，请检查可用空间",null);
                    }
                });
            } catch(Exception ignored) { }
        }
    }

    private void export(int id,JSONObject data) {
        if (exportData!=null) {reply(id,"请先完成上一次导出",null);return;}
        exportId=id;
        exportData=data.optString("content");
        Intent pick=new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE,data.optString("name"));
        try {startActivityForResult(pick,1);}
        catch(Exception ex){exportData=null;reply(id,"未找到文件管理器",null);}
    }
    @Override protected void onActivityResult(int code,int result,Intent data) {
        super.onActivityResult(code,result,data);
        if(code!=1 || exportData==null)return;
        String text=exportData;
        int id=exportId;
        exportData=null;
        if (result!=RESULT_OK || data==null || data.getData()==null) {reply(id,"已取消保存",null);return;}
        worker.execute(()->{
            try (OutputStream stream=getContentResolver().openOutputStream(data.getData())) {
                stream.write(text.getBytes(StandardCharsets.UTF_8));
                reply(id,null,null);
            } catch(Exception ex){reply(id,"文件保存失败",null);}
        });
    }

    private void navigateBack() {
        web.evaluateJavascript("(function(){if(location.hash.length>2 || document.querySelector('.dict-popover'))"+
            "{window.dispatchEvent(new Event('cet-back'));return true}return false})()",
            result -> {if (!"true".equals(result)) moveTaskToBack(true);});
    }
    @Override public void onBackPressed() {navigateBack();}
    @Override protected void onPause() {
        if (web!=null) { web.evaluateJavascript("window.dispatchEvent(new Event('cet-pause'))",null); web.onPause(); }
        super.onPause();
    }
    @Override protected void onResume() {super.onResume(); if (web!=null) web.onResume();}
    @Override protected void onDestroy() {
        closed=true;
        if(web!=null) {web.removeJavascriptInterface("cetAndroid");web.destroy();}
        if(media!=null) media.stop();
        transfer.shutdownNow();
        if (db!=null) worker.execute(()->db.close());
        worker.shutdown();
        super.onDestroy();
    }
}
