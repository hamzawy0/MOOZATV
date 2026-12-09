"""
Generates assets/HeadlessBridge.jar containing HeadlessBridge.class.
HeadlessBridge.main(String[]) starts CNCVerse Bridge headlessly on port 8080:
    BridgeRuntime.INSTANCE.setHeadlessMode(true);
    BridgeRuntime.INSTANCE.initState();
    BridgeRuntime.INSTANCE.startBridge(8080, new HeadlessBridge());
    while (true) Thread.sleep(60000L);
"""
import struct
import zipfile
from pathlib import Path


def build_class_bytes() -> bytes:
    cp: list[bytes] = [b""]  # 1-indexed

    def add_utf8(s: str) -> int:
        b = s.encode("utf-8")
        cp.append(struct.pack(">BH", 1, len(b)) + b)
        return len(cp) - 1

    def add_class(name: str) -> int:
        idx = add_utf8(name)
        cp.append(struct.pack(">BH", 7, idx))
        return len(cp) - 1

    def add_nat(name: str, desc: str) -> int:
        n = add_utf8(name)
        d = add_utf8(desc)
        cp.append(struct.pack(">BHH", 12, n, d))
        return len(cp) - 1

    def add_fieldref(cls: str, name: str, desc: str) -> int:
        c = add_class(cls)
        nt = add_nat(name, desc)
        cp.append(struct.pack(">BHH", 9, c, nt))
        return len(cp) - 1

    def add_methodref(cls: str, name: str, desc: str) -> int:
        c = add_class(cls)
        nt = add_nat(name, desc)
        cp.append(struct.pack(">BHH", 10, c, nt))
        return len(cp) - 1

    def add_long(val: int) -> int:
        cp.append(struct.pack(">Bq", 5, val))
        cp.append(b"")  # longs take 2 slots
        return len(cp) - 2

    # Classes
    c_this = add_class("HeadlessBridge")
    c_obj = add_class("java/lang/Object")
    c_cont = add_class("kotlin/coroutines/Continuation")
    c_br = add_class("com/cncverse/stremiobridge/server/BridgeRuntime")
    c_pp = add_class("com/cncverse/stremiobridge/server/PlatformPaths")
    c_rm = add_class("com/cncverse/stremiobridge/repo/RepoManager")
    c_gpm = add_class("com/cncverse/stremiobridge/plugin/GlobalPluginManager")
    c_pl = add_class("com/cncverse/stremiobridge/plugin/PluginLoader")
    c_file = add_class("java/io/File")
    c_ecc = add_class("kotlin/coroutines/EmptyCoroutineContext")
    c_thr = add_class("java/lang/Thread")
    c_int = add_class("java/lang/Integer")
    c_ps = add_class("java/io/PrintStream")
    c_sys = add_class("java/lang/System")

    # Refs
    f_br_inst = add_fieldref("com/cncverse/stremiobridge/server/BridgeRuntime", "INSTANCE", "Lcom/cncverse/stremiobridge/server/BridgeRuntime;")
    f_pp_inst = add_fieldref("com/cncverse/stremiobridge/server/PlatformPaths", "INSTANCE", "Lcom/cncverse/stremiobridge/server/PlatformPaths;")
    f_rm_inst = add_fieldref("com/cncverse/stremiobridge/repo/RepoManager", "INSTANCE", "Lcom/cncverse/stremiobridge/repo/RepoManager;")
    f_gpm_inst = add_fieldref("com/cncverse/stremiobridge/plugin/GlobalPluginManager", "INSTANCE", "Lcom/cncverse/stremiobridge/plugin/GlobalPluginManager;")
    f_ecc_inst = add_fieldref("kotlin/coroutines/EmptyCoroutineContext", "INSTANCE", "Lkotlin/coroutines/EmptyCoroutineContext;")
    m_obj_init = add_methodref("java/lang/Object", "<init>", "()V")
    m_this_init = add_methodref("HeadlessBridge", "<init>", "()V")
    m_pl_init = add_methodref("com/cncverse/stremiobridge/plugin/PluginLoader", "<init>", "()V")
    m_set_loader = add_methodref("com/cncverse/stremiobridge/plugin/GlobalPluginManager", "setLoader", "(Lcom/cncverse/stremiobridge/plugin/PluginLoader;)V")
    m_get_cache = add_methodref("com/cncverse/stremiobridge/server/PlatformPaths", "getCacheDir", "()Ljava/io/File;")
    m_abs_path = add_methodref("java/io/File", "getAbsolutePath", "()Ljava/lang/String;")
    m_set_cache = add_methodref("com/cncverse/stremiobridge/server/BridgeRuntime", "setCacheDir", "(Ljava/lang/String;)V")
    m_load_repos = add_methodref("com/cncverse/stremiobridge/repo/RepoManager", "loadSavedRepos", "()V")
    m_ps_init = add_methodref("java/io/PrintStream", "<init>", "(Ljava/lang/String;)V")
    m_set_err = add_methodref("java/lang/System", "setErr", "(Ljava/io/PrintStream;)V")
    m_set_out = add_methodref("java/lang/System", "setOut", "(Ljava/io/PrintStream;)V")
    m_set_headless = add_methodref("com/cncverse/stremiobridge/server/BridgeRuntime", "setHeadlessMode", "(Z)V")
    m_init_state = add_methodref("com/cncverse/stremiobridge/server/BridgeRuntime", "initState", "()V")
    m_start_bridge = add_methodref("com/cncverse/stremiobridge/server/BridgeRuntime", "startBridge", "(ILkotlin/coroutines/Continuation;)Ljava/lang/Object;")
    m_get_int = add_methodref("java/lang/Integer", "getInteger", "(Ljava/lang/String;I)Ljava/lang/Integer;")
    m_int_val = add_methodref("java/lang/Integer", "intValue", "()I")
    m_sleep = add_methodref("java/lang/Thread", "sleep", "(J)V")
    l_60s = add_long(60000)
    s_log = add_utf8("bridge_boot.log")
    cp.append(struct.pack(">BH", 8, s_log))
    str_log = len(cp) - 1
    s_prop = add_utf8("moozatv.port")
    cp.append(struct.pack(">BH", 8, s_prop))
    str_prop = len(cp) - 1

    # Names & descriptors
    u_code = add_utf8("Code")
    u_init = add_utf8("<init>")
    u_void = add_utf8("()V")
    u_getctx = add_utf8("getContext")
    u_getctx_d = add_utf8("()Lkotlin/coroutines/CoroutineContext;")
    u_res = add_utf8("resumeWith")
    u_res_d = add_utf8("(Ljava/lang/Object;)V")
    u_main = add_utf8("main")
    u_main_d = add_utf8("([Ljava/lang/String;)V")

    def make_method(acc: int, name_i: int, desc_i: int, max_stack: int, max_locals: int, code: bytes) -> bytes:
        attr_len = 12 + len(code)
        code_attr = struct.pack(">HIHH", u_code, attr_len, max_stack, max_locals) + struct.pack(">I", len(code)) + code + struct.pack(">HH", 0, 0)
        return struct.pack(">HHHH", acc, name_i, desc_i, 1) + code_attr

    # <init>(): super(); return;
    code_init = bytes([0x2A, 0xB7]) + struct.pack(">H", m_obj_init) + bytes([0xB1])
    # getContext(): getstatic EmptyCoroutineContext.INSTANCE; areturn
    code_getctx = bytes([0xB2]) + struct.pack(">H", f_ecc_inst) + bytes([0xB0])
    # resumeWith(Object): return
    code_res = bytes([0xB1])
    # main(String[]):
    #   getstatic BridgeRuntime.INSTANCE; iconst_1; invokevirtual setHeadlessMode(Z)V
    #   getstatic BridgeRuntime.INSTANCE; invokevirtual initState()V
    #   getstatic BridgeRuntime.INSTANCE; sipush 8080; new HeadlessBridge; dup; invokespecial <init>; invokevirtual startBridge; pop
    #   loop: ldc2_w 60000L; invokestatic Thread.sleep(J)V; goto loop
    code_main = bytearray()
    # Redirect stdout & stderr to bridge_boot.log
    code_main += bytes([0xBB]) + struct.pack(">H", c_ps) + bytes([0x59, 0x12, str_log, 0xB7]) + struct.pack(">H", m_ps_init)
    code_main += bytes([0x59])  # dup PrintStream
    code_main += bytes([0xB8]) + struct.pack(">H", m_set_err)
    code_main += bytes([0xB8]) + struct.pack(">H", m_set_out)
    # GlobalPluginManager.INSTANCE.setLoader(new PluginLoader())
    code_main += bytes([0xB2]) + struct.pack(">H", f_gpm_inst)
    code_main += bytes([0xBB]) + struct.pack(">H", c_pl) + bytes([0x59, 0xB7]) + struct.pack(">H", m_pl_init)
    code_main += bytes([0xB6]) + struct.pack(">H", m_set_loader)
    # RepoManager.INSTANCE.loadSavedRepos()
    code_main += bytes([0xB2]) + struct.pack(">H", f_rm_inst)
    code_main += bytes([0xB6]) + struct.pack(">H", m_load_repos)
    # BridgeRuntime.INSTANCE.setCacheDir(PlatformPaths.INSTANCE.getCacheDir().getAbsolutePath())
    code_main += bytes([0xB2]) + struct.pack(">H", f_br_inst)
    code_main += bytes([0xB2]) + struct.pack(">H", f_pp_inst)
    code_main += bytes([0xB6]) + struct.pack(">H", m_get_cache)
    code_main += bytes([0xB6]) + struct.pack(">H", m_abs_path)
    code_main += bytes([0xB6]) + struct.pack(">H", m_set_cache)
    code_main += bytes([0xB2]) + struct.pack(">H", f_br_inst)
    code_main += bytes([0x04])  # iconst_1 (true)
    code_main += bytes([0xB6]) + struct.pack(">H", m_set_headless)
    code_main += bytes([0xB2]) + struct.pack(">H", f_br_inst)
    code_main += bytes([0xB6]) + struct.pack(">H", m_init_state)
    code_main += bytes([0xB2]) + struct.pack(">H", f_br_inst)
    # Integer.getInteger("moozatv.port", 18080).intValue()
    code_main += bytes([0x12, str_prop, 0x11]) + struct.pack(">h", 18080)
    code_main += bytes([0xB8]) + struct.pack(">H", m_get_int)
    code_main += bytes([0xB6]) + struct.pack(">H", m_int_val)
    code_main += bytes([0xBB]) + struct.pack(">H", c_this) + bytes([0x59, 0xB7]) + struct.pack(">H", m_this_init)
    code_main += bytes([0xB6]) + struct.pack(">H", m_start_bridge) + bytes([0x57])  # pop
    code_main += bytes([0xB1])  # return immediately; Ktor/coroutines run in background!

    methods = [
        make_method(0x0001, u_init, u_void, 1, 1, code_init),
        make_method(0x0001, u_getctx, u_getctx_d, 1, 1, code_getctx),
        make_method(0x0001, u_res, u_res_d, 0, 2, code_res),
        make_method(0x0009, u_main, u_main_d, 4, 1, bytes(code_main)),
    ]

    out = bytearray()
    out += struct.pack(">IHHH", 0xCAFEBABE, 0, 50, len(cp))  # Java 6 (major 50, no StackMapTable needed)
    for entry in cp[1:]:
        out += entry
    out += struct.pack(">HHHH", 0x0021, c_this, c_obj, 1)  # public class, 1 interface
    out += struct.pack(">H", c_cont)
    out += struct.pack(">H", 0)  # 0 fields
    out += struct.pack(">H", len(methods))
    for m in methods:
        out += m
    out += struct.pack(">H", 0)  # 0 class attrs
    return bytes(out)


def main():
    assets = Path(__file__).resolve().parent.parent / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    jar_path = assets / "HeadlessBridge.jar"
    cls_bytes = build_class_bytes()
    with zipfile.ZipFile(jar_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("HeadlessBridge.class", cls_bytes)
    print(f"Generated {jar_path} ({len(cls_bytes)} bytes class)")


if __name__ == "__main__":
    main()
