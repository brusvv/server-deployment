        for label in (
            "HAProxy syntax", "Remnawave SNI route", "SNI route precedence",
            "Xray loopback target", "Xray PROXY sender", "WEB TLS PROXY receiver",
            "WEB TLS backend target", "MTProto backend target", "WEB HTTP backend target",
            "Selfmask frontend", "Selfmask site route", "PROXY_PORT agreement",
        ):
            assert label in good.stdout, f"missing {label}:\\n{good.stdout}"
