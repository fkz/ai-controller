package de.fkz.aicontroller;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.spec.*;
import java.util.Arrays;
import javax.crypto.*;
import javax.crypto.spec.*;

// RFC 8291, single aes128gcm record (RFC 8188).
final class WebPush {
    static KeyPair generate() throws GeneralSecurityException {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
        generator.initialize(new ECGenParameterSpec("secp256r1"));
        return generator.generateKeyPair();
    }

    static byte[] point(byte[] encoded) {
        return Arrays.copyOfRange(encoded, encoded.length - 65, encoded.length);
    }

    // All three HKDF outputs fit in one SHA-256 block.
    private static byte[] derive(byte[] secret, byte[] salt, String label, int size, byte[]... context)
            throws GeneralSecurityException {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(salt, "HmacSHA256"));
        mac.init(new SecretKeySpec(mac.doFinal(secret), "HmacSHA256"));
        mac.update(label.getBytes(StandardCharsets.US_ASCII));
        mac.update((byte) 0);
        for (byte[] part : context) mac.update(part);
        mac.update((byte) 1);
        return Arrays.copyOf(mac.doFinal(), size);
    }

    static byte[] decrypt(byte[] message, byte[] pub, byte[] priv, byte[] auth)
            throws GeneralSecurityException {
        if (message.length < 103 || message.length > 4096 || message[20] != 65 ||
                message[21] != 4 || ByteBuffer.wrap(message).getInt(16) != 4096)
            throw new GeneralSecurityException("Invalid Web Push record");
        byte[] salt = Arrays.copyOf(message, 16);
        byte[] sender = Arrays.copyOfRange(message, 21, 86);
        byte[] encoded = pub.clone();
        System.arraycopy(sender, 0, encoded, encoded.length - 65, 65);
        KeyFactory factory = KeyFactory.getInstance("EC");
        KeyAgreement agreement = KeyAgreement.getInstance("ECDH");
        agreement.init(factory.generatePrivate(new PKCS8EncodedKeySpec(priv)));
        agreement.doPhase(factory.generatePublic(new X509EncodedKeySpec(encoded)), true);
        byte[] ikm = derive(agreement.generateSecret(), auth, "WebPush: info", 32, point(pub), sender);
        byte[] key = derive(ikm, salt, "Content-Encoding: aes128gcm", 16);
        byte[] nonce = derive(ikm, salt, "Content-Encoding: nonce", 12);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce));
        byte[] data = cipher.doFinal(message, 86, message.length - 86);
        int end = data.length - 1;
        while (end >= 0 && data[end] == 0) end--;
        if (end < 0 || data[end] != 2) throw new GeneralSecurityException("Invalid delimiter");
        return Arrays.copyOf(data, end);
    }
}
