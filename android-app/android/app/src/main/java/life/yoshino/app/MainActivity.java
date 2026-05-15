package life.yoshino.app;

import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import androidx.appcompat.app.AlertDialog;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    private WebView webView;
    private SharedPreferences prefs;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("yoshino", MODE_PRIVATE);

        String savedUrl = prefs.getString("server_url", "");
        if (savedUrl.isEmpty()) {
            showUrlDialog();
        } else {
            loadUrl(savedUrl);
        }
    }

    private void loadUrl(String url) {
        if (!url.startsWith("http://") && !url.startsWith("https://")) {
            url = "http://" + url;
        }
        // 直接加载服务器 URL，绕过本地页面
        webView = getBridge().getWebView();
        webView.setWebViewClient(new WebViewClient());
        webView.getSettings().setJavaScriptEnabled(true);
        webView.getSettings().setDomStorageEnabled(true);
        webView.loadUrl(url);
    }

    private void showUrlDialog() {
        AlertDialog.Builder builder = new AlertDialog.Builder(this);
        builder.setTitle("设置服务器地址");
        builder.setMessage("请输入芳乃服务器的地址（如 10.236.2.41:5000）");

        final EditText input = new EditText(this);
        input.setHint("10.236.2.41:5000");
        builder.setView(input);

        builder.setPositiveButton("连接", new DialogInterface.OnClickListener() {
            @Override
            public void onClick(DialogInterface dialog, int which) {
                String url = input.getText().toString().trim();
                prefs.edit().putString("server_url", url).apply();
                loadUrl(url);
            }
        });
        builder.setCancelable(false);
        builder.show();
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            // 长按返回键时弹出修改服务器地址
            new AlertDialog.Builder(this)
                .setTitle("修改服务器地址")
                .setMessage("要修改服务器地址吗？")
                .setPositiveButton("修改", (d, w) -> {
                    prefs.edit().remove("server_url").apply();
                    showUrlDialog();
                })
                .setNegativeButton("退出", (d, w) -> finish())
                .show();
        }
    }
}
