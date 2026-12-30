package de.fkz.aicontroller;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.io.IOException;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.spec.GCMParameterSpec;
import org.json.JSONObject;

final class Vault {
    private static final String PREFS = "controller";
    private static final String ALIAS = "controller";

    static synchronized JSONObject load(Context context) throws Exception {
        return load(context, "");
    }

    private static JSONObject load(Context context, String prefix) throws Exception {
        SharedPreferences prefs = context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        if (!prefs.contains(prefix + "data")) return null;
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        byte[] iv = Base64.decode(prefs.getString(prefix + "iv", ""), Base64.NO_WRAP);
        cipher.init(Cipher.DECRYPT_MODE, store.getKey(ALIAS, null), new GCMParameterSpec(128, iv));
        byte[] data = Base64.decode(prefs.getString(prefix + "data", ""), Base64.NO_WRAP);
        return new JSONObject(new String(cipher.doFinal(data), "UTF-8"));
    }

    static synchronized void save(Context context, JSONObject credentials) throws Exception {
        save(context, credentials, "");
    }

    private static void save(Context context, JSONObject credentials, String prefix) throws Exception {
        SharedPreferences prefs = context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (!store.containsAlias(ALIAS)) {
            KeyGenerator generator = KeyGenerator.getInstance("AES", "AndroidKeyStore");
            generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            generator.generateKey();
        }
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, store.getKey(ALIAS, null));
        byte[] data = cipher.doFinal(credentials.toString().getBytes("UTF-8"));
        if (!prefs.edit().putString(prefix + "iv", Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
                .putString(prefix + "data", Base64.encodeToString(data, Base64.NO_WRAP)).commit()) {
            throw new IOException("Speichern fehlgeschlagen");
        }
    }

    static synchronized JSONObject pushKeys(Context context, String url, String token) throws Exception {
        JSONObject keys = load(context, "push");
        if (keys != null && url.equals(keys.optString("url")) && token.equals(keys.optString("token"))) return keys;
        java.security.KeyPair pair = WebPush.generate();
        byte[] auth = new byte[16];
        new java.security.SecureRandom().nextBytes(auth);
        keys = new JSONObject().put("url", url).put("token", token)
            .put("auth", Base64.encodeToString(auth, Base64.NO_WRAP))
            .put("pub", Base64.encodeToString(pair.getPublic().getEncoded(), Base64.NO_WRAP))
            .put("priv", Base64.encodeToString(pair.getPrivate().getEncoded(), Base64.NO_WRAP));
        save(context, keys, "push");
        return keys;
    }

    static synchronized void forget(Context context) throws IOException {
        SharedPreferences prefs = context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        if (!prefs.edit().clear().commit()) throw new IOException("Löschen fehlgeschlagen");
    }
}
