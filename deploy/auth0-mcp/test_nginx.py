import unittest
from patch_nginx import find_block,HOST

class Vhost(unittest.TestCase):
    def test_only_tls_target(self):
        s="server { listen 80; server_name "+HOST+"; } \nserver { listen 443 ssl; server_name "+HOST+"; location / { return 200; } }"
        p=find_block(s)
        self.assertEqual(len(p),1)
        self.assertIn("listen 443 ssl",s[p[0]:])
    def test_wrong_host(self):
        self.assertEqual(find_block("server { listen 443 ssl; server_name other.invalid; }"),[])
    def test_conflict(self):
        with self.assertRaises(ValueError):
            find_block("server { listen 443 ssl; server_name "+HOST+"; location = /infra/mcp { return 200; } }")
    def test_quoted_brace_does_not_hide_conflict(self):
        s='server { listen 443 ssl; server_name '+HOST+'; location / { return 200 "}"; } location = /infra/mcp { return 200; } }'
        with self.assertRaises(ValueError):find_block(s)
    def test_comment_and_ipv6(self):
        s="# server { listen 443 ssl; server_name "+HOST+"; }\nserver { listen [::]:443 ssl; server_name "+HOST+"; location / { return 200 \"}\"; } }"
        self.assertEqual(len(find_block(s)),1)

if __name__=="__main__":unittest.main()
