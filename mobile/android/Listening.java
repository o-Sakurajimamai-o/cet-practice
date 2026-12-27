package io.github.cetpractice.mobile;

import android.content.Context;
import org.json.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;

final class Listening {
    private final File directory;
    private final Map<String, JSONObject> catalog = new HashMap<>();
    private final String url;
    private final long length;
    private volatile String current;
    private volatile boolean stop;

    Listening(Context app) throws Exception {
        directory = new File(app.getFilesDir(), "listening");
        if (!directory.isDirectory() && !directory.mkdirs()) throw new IOException();
        try (InputStream in=app.getAssets().open("site/bank/audio.json");
             ByteArrayOutputStream bytes=new ByteArrayOutputStream()) {
            byte[] buf=new byte[8192];
            for(int n;(n=in.read(buf))!=-1;) bytes.write(buf,0,n);
            JSONObject manifest=new JSONObject(bytes.toString("UTF-8"));
            url=manifest.getString("url");
            length=manifest.getLong("length");
            JSONArray files=manifest.getJSONArray("files");
            for(int i=0;i<files.length();i++){
                JSONObject f=files.getJSONObject(i);
                catalog.put(f.getString("sha256"),f);
            }
        }
    }
    private File path(String id,String suffix) {
        if(!catalog.containsKey(id)) throw new IllegalArgumentException();
        return new File(directory,id+suffix);
    }
    File available(String id) {
        File dest=path(id,".m4a");
        return dest.isFile() && dest.length()==catalog.get(id).optLong("size") ? dest : null;
    }
    JSONObject status() throws JSONException {
        JSONObject result=new JSONObject();
        for(String id:catalog.keySet()){
            File f=available(id);
            long n=f!=null ? f.length() : path(id,".part").length();
            if (n>0) result.put(id,f!=null?n:-n);
        }
        return result;
    }
    void stop(){stop=true;}
    void cancel(String id){if(id.equals(current))stop=true;}
    void remove(String id) throws IOException {
        if(id.equals(current)) throw new IOException();
        for(String suffix:new String[]{".m4a",".part"}){
            File f=path(id,suffix);
            if(f.exists()&&!f.delete()) throw new IOException();
        }
    }
    void download(String id) throws Exception {
        if(available(id)!=null) return;
        stop=false;
        current=id;
        try {
            JSONObject entry=catalog.get(id);
            long offset=entry.getLong("offset"),size=entry.getLong("size");
            File part=path(id,".part");
            if(part.length()>size && !part.delete()) throw new IOException();
            long have=part.length();
            if(directory.getUsableSpace()<size-have+1048576) throw new IOException();
            if(have<size) transfer(part,offset+have,offset+size-1);
            if(stop) throw new InterruptedIOException();
            MessageDigest hash=MessageDigest.getInstance("SHA-256");
            byte[] buffer=new byte[65536];
            try(InputStream in=new FileInputStream(part)){
                for(int n;(n=in.read(buffer))!=-1;)hash.update(buffer,0,n);
            }
            StringBuilder digest=new StringBuilder();
            for(byte b:hash.digest())digest.append(String.format(Locale.ROOT,"%02x",b&255));
            if(!digest.toString().equals(id)){part.delete();throw new IOException();}
            if(!part.renameTo(path(id,".m4a")))throw new IOException();
        } finally {current=null;}
    }
    private void transfer(File part,long first,long last) throws IOException {
        URL link=new URL(url);
        for(int i=0;i<6;i++){
            String host=link.getHost();
            if(!"https".equals(link.getProtocol()) ||
                !(host.equals("github.com")||host.endsWith(".githubusercontent.com"))) throw new IOException();
            HttpURLConnection conn=(HttpURLConnection)link.openConnection();
            try {
                conn.setRequestProperty("Range","bytes="+first+"-"+last);
                conn.setRequestProperty("Accept-Encoding","identity");
                conn.setRequestProperty("User-Agent","CET-Practice-Android");
                conn.setConnectTimeout(18000);
                conn.setReadTimeout(25000);
                conn.setInstanceFollowRedirects(false);
                int code=conn.getResponseCode();
                if(code>=300 && code<400){
                    link=new URL(link,conn.getHeaderField("Location"));
                    continue;
                }
                long left=last-first+1;
                if(code!=206 || conn.getContentLengthLong()!=left ||
                    !("bytes "+first+"-"+last+"/"+length).equals(conn.getHeaderField("Content-Range")))throw new IOException();
                try(InputStream in=conn.getInputStream();FileOutputStream out=new FileOutputStream(part,true)){
                    byte[] buffer=new byte[65536];
                    while(left>0){
                        if(stop||Thread.currentThread().isInterrupted())throw new InterruptedIOException();
                        int n=in.read(buffer,0,(int)Math.min(buffer.length,left));
                        if(n<0)throw new EOFException();
                        out.write(buffer,0,n);
                        left-=n;
                    }
                }
                return;
            } finally {conn.disconnect();}
        }
        throw new IOException();
    }
}
