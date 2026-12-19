import importlib.machinery
import importlib.util
import unittest
loader=importlib.machinery.SourceFileLoader("signing","publish_android.payload")
spec=importlib.util.spec_from_loader("signing",loader)
m=importlib.util.module_from_spec(spec);loader.exec_module(m)

class SigningChecks(unittest.TestCase):
    def test_package_version(self):
        m.identity("package: name='com.petherson.avc' versionCode='35' versionName='0.1.3'",35)
        for bad in ("package: name='com.other.app' versionCode='35'","package: name='com.petherson.avc' versionCode='34'","not a package"):
            with self.assertRaises(RuntimeError):m.identity(bad,35)
    def test_keytool_fingerprint(self):
        colon=":".join(m.CERT[i:i+2].upper() for i in range(0,64,2))
        m.key_certificate("  SHA256: "+colon)
        with self.assertRaises(RuntimeError):m.key_certificate("  SHA256: "+colon+"\n  SHA256: "+colon)
        with self.assertRaises(RuntimeError):m.key_certificate("  SHA256: "+":".join(["AA"]*32))
    def test_only_original_certificate(self):
        m.certificate("Signer #1 certificate SHA-256 digest: "+m.CERT)
        for bad in ("Signer #1 certificate SHA-256 digest: "+"a"*64,
                    "Signer #1 certificate SHA-256 digest: "+m.CERT+"\nSigner #2 certificate SHA-256 digest: "+m.CERT):
            with self.assertRaises(RuntimeError):m.certificate(bad)
if __name__=="__main__":unittest.main()
