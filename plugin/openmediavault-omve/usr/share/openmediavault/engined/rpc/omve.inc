<?php
/**
 * OMVE dashboard data: server, containers, virtual machines, storage and issues.
 * Read methods plus three small settings (critical items, dismissed issues), all admin-only.
 *
 * Levels: ok (green), warn (yellow), bad (red), off (orange: stopped, not important),
 * none (neutral). Only bad/warn items become issues; "off" never notifies.
 */
class OMVRpcServiceOmve extends \OMV\Rpc\ServiceAbstract
{
    const STATS_CACHE = "/run/omve/docker-stats.jsonl";   // last `docker stats` (background)
    const STATS_TTL = 3;          // seconds before a new reading is started
    const CONF = "/etc/omve/dashboard.json";
    const CRITICAL_LABEL = "omve.critical";
    const SMART_FILE = "/var/lib/omve/smart.json";   // written by omve-smart every 30 min
    const COLLECTD = "/var/lib/rrdcached/db/localhost";      // OMV's own statistics (collectd)
    const RRD_SOCK = "unix:/run/rrdcached.sock";
    const LANG_DIR = "/usr/share/openmediavault-omve/www/lang";   // one JSON per language
    const LANG_FILE = "/etc/omve/language";   // server default (OMVE writes it from the profile)
    const LANGS = ["es", "en", "pt", "fr", "de", "it"];
    const EVENTS_CONF = "/etc/omve/events.conf";            // DIR, KEEP_MONTHS (Block 7)
    const EVENTS_STATE = "/var/lib/omve/events.state.json";  // omve-events' last run
    const EVENTS_SPOOL = "/var/lib/omve/events.spool.jsonl"; // fallback: events folder missing
    const EVENTS_MAX = 5000;
    const VERSION_FILE = "/etc/omve/version";      // OMVE version that last configured the server
    const ARRAY_FILE = "/etc/omve/array.json";      // array tier and its disks (omve storage)
    const NIGHTLY_CONF = "/etc/omve/nightly.json";    // what the nightly job does (omve backup)
    const NIGHTLY_FILE = "/var/lib/omve/nightly.json"; // its last result (omve-nightly)
    const SYNC_WARN = 2 * 86400;                      // parity not synced: yellow, then red
    const SYNC_BAD = 7 * 86400;
    const BACKUP_BAD = 2 * 86400;                     // no good backup for 2 days: red
    const MAP_FILE = "/etc/omve/storage-map.json";      // where each thing should be (omve apply)
    const MAP_RESULT = "/var/lib/omve/storage-map.json"; // where it was at the last check (apply/nightly)

    /** Language of the texts of this request (page: its own; mails and OMV cards: server default). */
    private $lang = "en";
    private $sysDev = null;   // system disk dev (isSystemDisk), and when it was read
    private $sysDevAt = 0;
    private $texts = [];

    public function getName()
    {
        return "Omve";
    }

    public function initialize()
    {
        $this->registerMethod("getOverview");
        $this->registerMethod("getAlerts");
        $this->registerMethod("getServer");
        $this->registerMethod("getContainers");
        $this->registerMethod("getVms");
        $this->registerMethod("getStorage");
        $this->registerMethod("getDisks");
        $this->registerMethod("getStorageMap");
        $this->registerMethod("getHistory");
        $this->registerMethod("getEvents");
        $this->registerMethod("setCritical");
        $this->registerMethod("dismissIssue");
        $this->registerMethod("restoreIssues");
        $this->registerMethod("ackEvents");
    }

    // ---- helpers -------------------------------------------------------------------------

    /** Use the language asked by the page, else the server default, else English. */
    private function useLang(?string $asked): void
    {
        $lang = in_array($asked, self::LANGS, true) ? $asked : trim(@file_get_contents(self::LANG_FILE) ?: "");
        $this->lang = in_array($lang, self::LANGS, true) ? $lang : "en";
        $this->texts = [];
    }

    /** Text in the current language ("{name}" replaced from $vars); English when missing. */
    private function t(string $key, array $vars = []): string
    {
        if (!$this->texts) {
            $en = json_decode(@file_get_contents(self::LANG_DIR . "/en.json") ?: "{}", true) ?: [];
            $own = json_decode(@file_get_contents(self::LANG_DIR . "/{$this->lang}.json") ?: "{}", true) ?: [];
            $this->texts = array_merge($en, $own);
        }
        $text = $this->texts[$key] ?? $key;
        foreach ($vars as $k => $v) $text = str_replace("{" . $k . "}", strval($v), $text);
        return $text;
    }

    /** ZFS state in words ("ONLINE" -> "correcto"). */
    private function zstate(string $state): string
    {
        $t = $this->t("z_$state");
        return ($t === "z_$state") ? strtolower($state) : $t;
    }

    /** Run a command (each argument escaped) and return its output lines; [] on failure. */
    private function run(array $argv): array
    {
        $cmd = new \OMV\System\Process(implode(" ", array_map("escapeshellarg", $argv)));
        $cmd->setQuiet(true);
        $output = [];
        $exitStatus = 0;
        $cmd->execute($output, $exitStatus);
        return ($exitStatus === 0) ? $output : [];
    }

    /** OMVE dashboard settings: critical items and dismissed issue ids. */
    private function loadConf(): array
    {
        $c = json_decode(@file_get_contents(self::CONF) ?: "{}", true) ?: [];
        // critical.<kind> = {name: true|false}: the user's choice, overriding compose labels.
        $norm = function ($v) {
            if (!is_array($v)) return [];
            return array_is_list($v) ? array_fill_keys($v, true) : array_map("boolval", $v);
        };
        return [
            "critical" => ["container" => $norm($c["critical"]["container"] ?? []), "vm" => $norm($c["critical"]["vm"] ?? [])],
            "dismissed" => $c["dismissed"] ?? [],
            // evack.<tile> = {ts, prev}: events up to ts are reviewed (Eventos tiles).
            "evack" => is_array($c["evack"] ?? null) ? $c["evack"] : [],
        ];
    }

    /** Write the settings atomically. */
    private function saveConf(array $c): void
    {
        @mkdir(dirname(self::CONF), 0755, true);
        $tmp = self::CONF . ".tmp";
        foreach (["container", "vm"] as $k) $c["critical"][$k] = (object) $c["critical"][$k];
        $c["evack"] = (object) ($c["evack"] ?? []);
        file_put_contents($tmp, json_encode($c, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE) . "\n");
        rename($tmp, self::CONF);
    }

    /** Traffic-light level for a percentage (storage: yellow / red only). */
    private function pctLevel(float $pct, float $warn = 70, float $bad = 90): string
    {
        return ($pct >= $bad) ? "bad" : (($pct >= $warn) ? "warn" : "ok");
    }

    /** Four-step level for live metrics: green, yellow, orange ("high"), red. */
    private function meterLevel(?float $v, float $yellow, float $orange, float $red): string
    {
        if ($v === null) return "none";
        return ($v >= $red) ? "bad" : (($v >= $orange) ? "high" : (($v >= $yellow) ? "warn" : "ok"));
    }

    /** The more serious of two levels. */
    private function worst(string $a, string $b): string
    {
        $order = ["idle", "none", "ok", "warn", "high", "bad"];
        return $order[max(array_search($a, $order), array_search($b, $order))];
    }

    /**
     * Every GPU, sorted by PCI address, as [pci, busy %|null, temp °C|null, integrated, vm]:
     * AMD (amdgpu gpu_busy_percent + hwmon; integrated = its hwmon has the APU-only "vddnb"
     * voltage), NVIDIA (nvidia-smi, always dedicated) and display devices bound to vfio-pci
     * (passed through to a VM: the host can no longer read them), Intel on the i915 driver (busy
     * = time out of RC6 sleep, intelBusy; integrated = PCI 00:02.0, its temperature is the CPU's).
     * Intel on the newer xe driver and virtual GPUs are left out.
     */
    private function gpus(): array
    {
        $list = [];
        foreach (glob("/sys/class/drm/card[0-9]*/device/gpu_busy_percent") ?: [] as $f) {
            $dev = dirname($f);
            $temp = null;
            $integrated = false;
            foreach (glob("$dev/hwmon/hwmon*") ?: [] as $h) {
                if (is_file("$h/temp1_input")) $temp = intval(@file_get_contents("$h/temp1_input")) / 1000;
                if (trim(@file_get_contents("$h/in1_label") ?: "") === "vddnb") $integrated = true;
            }
            $list[basename(realpath($dev) ?: $dev)] = [floatval(trim(@file_get_contents($f) ?: "0")), $temp, $integrated, false];
        }
        foreach (glob("/sys/class/drm/card[0-9]*") ?: [] as $card) {
            if (!preg_match('/card[0-9]+$/', $card)) continue;
            if (basename(@readlink("$card/device/driver") ?: "") !== "i915") continue;
            $pci = basename(realpath("$card/device") ?: "");
            $busy = $this->intelBusy($card, $pci);
            if ($pci === "" || $busy === null) continue;
            $list[$pci] = [$busy, null, str_ends_with($pci, ":00:02.0"), false];
        }
        foreach ($this->run(["nvidia-smi", "--query-gpu=pci.bus_id,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"]) as $l) {
            $f = array_map("trim", explode(",", $l));
            if (!is_numeric($f[1] ?? null)) continue;
            $list[strtolower(substr($f[0], -12))] = [floatval($f[1]), is_numeric($f[2] ?? null) ? floatval($f[2]) : null, false, false];
        }
        foreach (glob("/sys/bus/pci/devices/*") ?: [] as $d) {
            if (!str_starts_with(trim(@file_get_contents("$d/class") ?: ""), "0x03")) continue;
            if (basename(@readlink("$d/driver") ?: "") === "vfio-pci") $list[basename($d)] = [null, null, false, true];
        }
        ksort($list);
        return array_map(fn($k, $v) => array_merge([$k], $v), array_keys($list), array_values($list));
    }

    /**
     * Network traffic in bytes/s since the previous call, as [upload, download]. Same interfaces
     * as the history chart (the ones OMV's collectd records, without lo); 0.25 s sample at first.
     */
    private function netRate(): array
    {
        $ifs = array_map(fn($d) => substr(basename($d), 10), glob(self::COLLECTD . "/interface-*", GLOB_ONLYDIR) ?: []);
        $ifs = array_values(array_diff($ifs, ["lo"]));
        $read = function () use ($ifs): array {
            $tx = $rx = 0.0;
            foreach (array_slice(@file("/proc/net/dev", FILE_IGNORE_NEW_LINES) ?: [], 2) as $l) {
                [$name, $data] = array_map("trim", explode(":", $l, 2) + [1 => ""]);
                $known = $ifs ? in_array($name, $ifs, true) : !preg_match('/^(lo|docker|veth|br-|virbr|vnet)/', $name);
                if (!$known) continue;
                $f = preg_split('/\s+/', $data);
                $rx += floatval($f[0] ?? 0);
                $tx += floatval($f[8] ?? 0);
            }
            return [$tx, $rx, microtime(true)];
        };
        $file = "/run/omve/net.sample";
        $prev = json_decode(@file_get_contents($file) ?: "null", true);
        if (!is_array($prev) || (microtime(true) - floatval($prev[2] ?? 0)) > 60) {
            $prev = $read();
            usleep(250000);
        }
        $now = $read();
        @mkdir(dirname($file), 0700, true);
        @file_put_contents($file, json_encode($now));
        $dt = $now[2] - $prev[2];
        if ($dt <= 0) return [0.0, 0.0];
        return [max(0, ($now[0] - $prev[0]) / $dt), max(0, ($now[1] - $prev[1]) / $dt)];
    }

    /** Bytes per second in short words, decimal comma outside English: "850 B/s", "1,2 MB/s". */
    private function rate(float $v): string
    {
        $u = ["B/s", "KB/s", "MB/s", "GB/s"];
        $i = 0;
        while ($v >= 1000 && $i < count($u) - 1) {
            $v /= 1000;
            $i++;
        }
        $txt = $i ? sprintf("%.1f", $v) : sprintf("%d", round($v));
        return (($this->lang === "en") ? $txt : str_replace(".", ",", $txt)) . " " . $u[$i];
    }

    /** Bytes to "1.92 GiB". */
    private function bytes(float $b): string
    {
        $units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
        $i = 0;
        while ($b >= 1024 && $i < count($units) - 1) {
            $b /= 1024;
            $i++;
        }
        return ($i === 0) ? sprintf("%d %s", $b, $units[$i]) : sprintf("%.2f %s", $b, $units[$i]);
    }

    /** Seconds to "3 d 4 h" / "5 h 12 min" / "8 min". */
    private function duration(int $s): string
    {
        $d = intdiv($s, 86400);
        $h = intdiv($s % 86400, 3600);
        $m = intdiv($s % 3600, 60);
        if ($d > 0) return sprintf("%d d %d h", $d, $h);
        if ($h > 0) return sprintf("%d h %d min", $h, $m);
        return sprintf("%d min", $m);
    }

    /** Highest CPU temperature in °C from hwmon (k10temp, zenpower, coretemp), or null. */
    private function cpuTemperature(): ?float
    {
        $best = null;
        foreach (glob("/sys/class/hwmon/hwmon*") as $dir) {
            $name = trim(@file_get_contents("$dir/name") ?: "");
            if (!in_array($name, ["k10temp", "zenpower", "coretemp", "cpu_thermal"])) continue;
            foreach (glob("$dir/temp*_input") as $f) {
                $t = intval(@file_get_contents($f)) / 1000;
                if ($t > 0 && ($best === null || $t > $best)) $best = $t;
            }
        }
        return $best;
    }

    /** ZRAM swap: [used bytes, size bytes, bytes in RAM, ratio] or null. */
    private function zram(): ?array
    {
        $lines = @file("/proc/swaps", FILE_IGNORE_NEW_LINES) ?: [];
        foreach (array_slice($lines, 1) as $l) {
            $f = preg_split('/\s+/', trim($l));
            if (!str_starts_with($f[0], "/dev/zram")) continue;
            $mm = preg_split('/\s+/', trim(@file_get_contents("/sys/block/" . basename($f[0]) . "/mm_stat") ?: ""));
            $orig = floatval($mm[0] ?? 0);
            $inRam = floatval($mm[2] ?? 0);
            return [floatval($f[3]) * 1024, floatval($f[2]) * 1024, $inRam,
                ($orig >= 16777216 && $inRam > 0) ? $orig / $inRam : null];
        }
        return null;
    }

    /** CPU busy % since the last call ([total, idle] jiffies kept in /run); 0.25 s sample at first. */
    /**
     * Intel i915 GPU use in % since the previous refresh: 100 - time asleep (RC6 residency, per
     * GT; the busiest GT counts, e.g. the media GT while Plex transcodes). null = no counter.
     */
    private function intelBusy(string $card, string $pci): ?float
    {
        $files = glob("$card/gt/gt[0-9]*/rc6_residency_ms") ?: [];
        if (!$files && is_file("$card/power/rc6_residency_ms")) $files = ["$card/power/rc6_residency_ms"];
        if (!$files) return null;
        $read = fn(): array => array_map(fn($f) => floatval(trim(@file_get_contents($f) ?: "0")), $files);
        $file = "/run/omve/gpu-" . preg_replace('/[^0-9a-f.]/', "_", $pci) . ".sample";
        $prev = json_decode(@file_get_contents($file) ?: "null", true);
        if (!is_array($prev) || count($prev[0] ?? []) !== count($files) || (microtime(true) - floatval($prev[1] ?? 0)) > 60) {
            $prev = [$read(), microtime(true)];
            usleep(250000);
        }
        $now = [$read(), microtime(true)];
        @mkdir(dirname($file), 0700, true);
        @file_put_contents($file, json_encode($now));
        $ms = ($now[1] - $prev[1]) * 1000;
        if ($ms <= 0) return 0.0;
        $busy = 0.0;
        foreach ($now[0] as $i => $v) {
            $asleep = $v - floatval($prev[0][$i] ?? $v);
            if ($asleep < 0) $asleep = $ms;                    // counter reset: count it as idle
            $busy = max($busy, 100 * (1 - min($asleep, $ms) / $ms));
        }
        return $busy;
    }

    private function cpuBusy(): float
    {
        $read = function (): array {
            $f = preg_split('/\s+/', trim(strtok(@file_get_contents("/proc/stat") ?: "cpu 0 0 0 0", "\n")));
            $v = array_map("floatval", array_slice($f, 1));
            return [array_sum($v), ($v[3] ?? 0) + ($v[4] ?? 0)];   // idle + iowait
        };
        $file = "/run/omve/cpu.sample";
        $prev = json_decode(@file_get_contents($file) ?: "null", true);
        if (!is_array($prev) || (time() - intval($prev[2] ?? 0)) > 60) {
            $a = $read();
            usleep(250000);
            $prev = [$a[0], $a[1], time()];
        }
        $now = $read();
        @mkdir(dirname($file), 0700, true);
        @file_put_contents($file, json_encode([$now[0], $now[1], time()]));
        $dt = $now[0] - $prev[0];
        return ($dt > 0) ? max(0, min(100, 100 * (1 - ($now[1] - $prev[1]) / $dt))) : 0.0;
    }

    /**
     * What the page needs from OMV's System.getInformation, without its 1 s CPU sample: the CPU
     * use is measured since the previous refresh instead (cpuBusy).
     */
    private function sysInfo(): array
    {
        $prd = new \OMV\ProductInfo();
        $mem = \OMV\System\System::getMemoryStats();
        try {
            $updates = count(\OMV\System\System::getAptUpgradeList());
        } catch (\Exception $e) {
            $updates = 0;
        }
        $u = posix_uname();
        return [
            "hostname" => gethostname(),
            "version" => sprintf("%s (%s)", $prd->getVersion(), $prd->getVersionName()),
            "kernel" => sprintf("%s %s", $u["sysname"], $u["release"]),
            "omve" => trim(strval(@file_get_contents(self::VERSION_FILE))),
            "cpuUtilization" => $this->cpuBusy(),
            "memTotal" => $mem["mem"]["total"], "memUsed" => $mem["mem"]["used"],
            "availablePkgUpdates" => $updates,
            "rebootRequired" => file_exists("/run/reboot-required"),
        ];
    }

    /** ZFS ARC: [size bytes, max bytes] or null without ZFS. */
    private function arc(): ?array
    {
        $size = $max = null;
        foreach (@file("/proc/spl/kstat/zfs/arcstats", FILE_IGNORE_NEW_LINES) ?: [] as $l) {
            $f = preg_split('/\s+/', trim($l));
            if (($f[0] ?? "") === "size") $size = floatval($f[2]);
            if (($f[0] ?? "") === "c_max") $max = floatval($f[2]);
        }
        return ($size === null) ? null : [$size, $max ?? 0];
    }

    // ---- disks: ZFS pool detail + SMART ----------------------------------------------------

    /** Pools as `zpool status -j` gives them (ZFS >= 2.3), keyed by name; [] if unavailable. */
    private function zpoolStatus(): array
    {
        $j = json_decode(implode("\n", $this->run(["zpool", "status", "-j", "--json-int", "-P"])), true);
        return $j["pools"] ?? [];
    }

    /** Last SMART readings by disk id (omve-smart): ["time" => ts, "disks" => [...]]. */
    private function smartData(): array
    {
        $j = json_decode(@file_get_contents(self::SMART_FILE) ?: "{}", true) ?: [];
        return ["time" => intval($j["time"] ?? 0), "disks" => $j["disks"] ?? []];
    }

    /** "ata-WDC_X-part1" or "/dev/disk/by-id/ata-WDC_X-part1" -> "ata-WDC_X" (whole disk). */
    private function wholeDisk(string $path): string
    {
        return preg_replace('/-part\d+$/', "", basename($path));
    }

    /** /dev/sdb1 -> /dev/sdb, /dev/nvme0n1p2 -> /dev/nvme0n1 (the disk behind a partition). */
    private function parentDev(string $dev): string
    {
        if (preg_match('#^(/dev/nvme\d+n\d+)p\d+$#', $dev, $m)) return $m[1];
        if (preg_match('#^(/dev/[a-z]+)\d+$#', $dev, $m)) return $m[1];
        return $dev;
    }

    /** SMART record for a pool member (by its by-id name, else by its /dev name), or null. */
    private function smartFor(string $path, array $smart): ?array
    {
        $id = $this->wholeDisk($path);
        if (isset($smart[$id])) return $smart[$id];
        $dev = $this->parentDev(realpath($path) ?: $path);
        foreach ($smart as $d) if (($d["dev"] ?? "") === $dev) return $d;
        return null;
    }

    /**
     * A disk's SMART health in plain words: [level, notes]. Each note: code (stable, for the
     * issue id), level (bad/warn, or none = shown only), text. Counters that are normal on old
     * disks (reallocated sectors, cable errors) only warn when they grow. The system disk has no
     * mirror: its wear (>= 90 %) and growing reallocated sectors are red (mailed by omve-alert).
     */
    private function diskAssess(array $d, bool $system = false): array
    {
        $notes = [];
        $note = function (string $code, string $level, string $text) use (&$notes) {
            $notes[] = ["code" => $code, "level" => $level, "text" => $text];
        };
        if (empty($d["smart"])) return ["none", $notes];
        if (($d["passed"] ?? null) === false) $note("failing", "bad", $this->t("n_failing"));
        if (($d["pending"] ?? 0) > 0) $note("pending", "bad", $this->t("n_pending", ["n" => $d["pending"]]));
        if (($d["uncorrectable"] ?? 0) > 0) $note("uncorrectable", "bad", $this->t("n_uncorrectable", ["n" => $d["uncorrectable"]]));
        $r = $d["realloc"] ?? null;
        $rb = $d["realloc_base"] ?? $r;
        if ($r !== null && $r > $rb) $note("realloc", $system ? "bad" : "warn", $this->t("n_realloc", ["a" => $rb, "b" => $r]));
        elseif ($r > 0) $note("realloc-old", "none", $this->t("n_realloc_old", ["n" => $r]));
        $c = $d["crc"] ?? null;
        $cb = $d["crc_base"] ?? $c;
        if ($c !== null && $c > $cb) $note("crc", "warn", $this->t("n_crc", ["a" => $cb, "b" => $c]));
        $t = $d["temp"] ?? null;
        if ($t !== null) {
            [$w, $b] = empty($d["rotational"]) ? [65, 75] : [50, 55];
            if ($t >= $b) $note("temp", "bad", $this->t("n_temp_bad", ["t" => $t]));
            elseif ($t >= $w) $note("temp", "warn", $this->t("n_temp_warn", ["t" => $t]));
        }
        $w = $d["wear"] ?? null;
        if ($w !== null && empty($d["nvme"])) {   // SATA SSD (system disk too): same limits as NVMe
            if ($system && $w >= 90) $note("ssd-wear", "bad", $this->t("n_sys_wear", ["p" => $w]));
            elseif ($w >= 100) $note("ssd-wear", "bad", $this->t("n_nvme_worn", ["p" => $w]));
            elseif ($w >= 90) $note("ssd-wear", "warn", $this->t("n_nvme_wear", ["p" => $w]));
        }
        $us = $d["unsafe"] ?? null;
        $ub = $d["unsafe_base"] ?? $us;
        if ($us !== null && $us > $ub) $note("unsafe", "warn", $this->t("n_unsafe", ["n" => $us - $ub]));
        $n = $d["nvme"] ?? null;
        if ($n) {
            if (($n["critical_warning"] ?? 0) > 0) $note("nvme-critical", "bad", $this->t("n_nvme_critical", ["c" => $n["critical_warning"]]));
            if (isset($n["spare"], $n["spare_threshold"]) && $n["spare"] < $n["spare_threshold"]) $note("nvme-spare", "bad", $this->t("n_nvme_spare", ["p" => $n["spare"]]));
            $u = $n["percentage_used"] ?? 0;
            if ($system && $u >= 90) $note("nvme-wear", "bad", $this->t("n_sys_wear", ["p" => $u]));
            elseif ($u >= 100) $note("nvme-wear", "bad", $this->t("n_nvme_worn", ["p" => $u]));
            elseif ($u >= 90) $note("nvme-wear", "warn", $this->t("n_nvme_wear", ["p" => $u]));
            if (($n["media_errors"] ?? 0) > 0) $note("nvme-media", "warn", $this->t("n_nvme_media", ["n" => $n["media_errors"]]));
        }
        $level = "ok";
        foreach ($notes as $x) if ($x["level"] !== "none") $level = $this->worst($level, $x["level"]);
        return [$level, $notes];
    }

    /** One disk for the page: identity, SMART values, level and notes. */
    private function diskInfo(array $d, int $now): array
    {
        [$level, $notes] = $this->diskAssess($d, $this->isSystemDisk($d));
        $type = !empty($d["usb"]) ? "USB" : (!empty($d["nvme"]) ? "NVMe" : (empty($d["rotational"]) ? "SSD" : "HDD"));
        return [
            "id" => $d["id"] ?? "", "name" => preg_replace('/^(ata|nvme|scsi|usb)-/', "", strval($d["id"] ?? "")),
            "dev" => $d["dev"] ?? "", "model" => $d["model"] ?? "", "serial" => $d["serial"] ?? "",
            "size" => isset($d["size"]) ? $this->bytes(floatval($d["size"])) : "—", "type" => $type,
            "smart" => $d["smart"] ?? null, "asleep" => !empty($d["asleep"]), "passed" => $d["passed"] ?? null,
            "temp" => $d["temp"] ?? null, "hours" => $d["hours"] ?? null,
            "readBytes" => $d["read_bytes"] ?? null, "writtenBytes" => $d["written_bytes"] ?? null,
            "spinHours" => $d["spin_hours"] ?? null, "busyMinutes" => $d["busy_minutes"] ?? null,
            "realloc" => $d["realloc"] ?? null, "pending" => $d["pending"] ?? null,
            "uncorrectable" => $d["uncorrectable"] ?? null, "crc" => $d["crc"] ?? null,
            "wear" => $d["nvme"]["percentage_used"] ?? $d["wear"] ?? null,
            "checked" => isset($d["checked"]) ? $this->duration(max(0, $now - intval($d["checked"]))) : null,
            "level" => $level, "notes" => $notes,
        ];
    }

    /** Flatten a vdev tree into rows: groups (mirror-0, raidz1-0...) and their disks. */
    private function vdevRows(array $vdev, int $depth, array $smart, int $now, array &$rows): void
    {
        foreach ($vdev["vdevs"] ?? [] as $v) {
            $isDisk = ($v["vdev_type"] ?? "") === "disk" || ($v["vdev_type"] ?? "") === "file";
            $state = strval($v["state"] ?? "");
            $errs = intval($v["read_errors"] ?? 0) + intval($v["write_errors"] ?? 0) + intval($v["checksum_errors"] ?? 0);
            $level = ($state !== "ONLINE") ? "bad" : ($errs > 0 ? "warn" : "ok");
            $sd = $isDisk ? $this->smartFor(strval($v["path"] ?? $v["name"] ?? ""), $smart) : null;
            $rows[] = [
                "kind" => $isDisk ? "disk" : "group", "depth" => $depth,
                "name" => $isDisk ? preg_replace('/^(ata|nvme|scsi|usb)-/', "", $this->wholeDisk(strval($v["name"] ?? ""))) : strval($v["name"] ?? ""),
                "path" => $isDisk ? $this->wholeDisk(strval($v["path"] ?? $v["name"] ?? "")) : "",
                "state" => $state, "stateText" => $this->zstate($state), "level" => $level,
                "read" => intval($v["read_errors"] ?? 0), "write" => intval($v["write_errors"] ?? 0),
                "cksum" => intval($v["checksum_errors"] ?? 0), "class" => strval($v["class"] ?? "normal"),
                "disk" => $sd ? $this->diskInfo($sd, $now) : null,
            ];
            if (!$isDisk) $this->vdevRows($v, $depth + 1, $smart, $now, $rows);
        }
    }

    /** Last scrub / resilver in plain words: [text, level]. */
    private function scanText(?array $s, int $now): array
    {
        if (!$s) return [$this->t("scan_never"), "none"];
        $resilver = ($s["function"] ?? "") === "RESILVER";
        $what = $this->t($resilver ? "scan_resilver" : "scan_scrub");
        if (($s["state"] ?? "") === "SCANNING") {
            $tot = floatval($s["to_examine"] ?? 0);
            $pct = $tot > 0 ? floor(floatval($s["examined"] ?? 0) * 100 / $tot) : 0;
            return [$this->t("scan_running", ["what" => $what, "pct" => $pct]), $resilver ? "warn" : "none"];
        }
        $ago = $this->duration(max(0, $now - intval($s["end_time"] ?? $now)));
        $errs = intval($s["errors"] ?? 0);
        if (($s["state"] ?? "") === "CANCELED") return [$this->t("scan_canceled", ["what" => $what, "ago" => $ago]), "warn"];
        if ($errs > 0) return [$this->t("scan_errors", ["what" => $what, "ago" => $ago, "n" => $errs]), "warn"];
        $old = ($now - intval($s["end_time"] ?? $now)) > 45 * 86400;
        return [$this->t("scan_ok", ["what" => $what, "ago" => $ago]), $old ? "warn" : "ok"];
    }

    /** Pools in detail and every disk with its SMART health (the "Discos" view). */
    public function getDisks($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        if (!empty($params)) $this->validateMethodParams($params, "rpc.omve.lang");
        $this->useLang($params["lang"] ?? null);
        $now = time();
        $sm = $this->smartData();
        $usage = [];
        foreach ($this->run(["zpool", "list", "-Hp", "-o", "name,alloc,size"]) as $l) {
            [$n, $a, $z] = preg_split('/\t/', $l);
            $usage[$n] = [floatval($a), floatval($z)];
        }
        $pools = [];
        $inPool = [];
        foreach ($this->zpoolStatus() as $name => $p) {
            $rows = [];
            $this->vdevRows($p["vdevs"][$name] ?? [], 0, $sm["disks"], $now, $rows);
            foreach ($rows as $r) if ($r["disk"]) $inPool[$r["disk"]["id"]] = true;
            [$a, $z] = $usage[$name] ?? [0, 0];
            [$scan, $scanLevel] = $this->scanText($p["scan_stats"] ?? null, $now);
            $state = strval($p["state"] ?? "");
            $pools[] = [
                "name" => $name, "state" => $state, "stateText" => $this->zstate($state),
                "level" => ($state !== "ONLINE") ? "bad" : "ok",
                "used" => $this->bytes($a), "size" => $this->bytes($z), "pct" => $z > 0 ? intval(round($a * 100 / $z)) : 0,
                "dataErrors" => intval($p["error_count"] ?? 0), "scan" => $scan, "scanLevel" => $scanLevel,
                "status" => trim(preg_replace('/\s+/', " ", strval($p["status"] ?? ""))),
                "action" => trim(preg_replace('/\s+/', " ", strval($p["action"] ?? ""))),
                "rows" => $rows,
            ];
        }
        $bulk = $this->bulkState($now);
        if ($bulk) {
            foreach ($bulk["disks"] as $i => $d) {
                $sd = $d["present"] ? $this->smartFor("/dev/disk/by-id/" . $d["id"], $sm["disks"]) : null;
                $bulk["disks"][$i]["disk"] = $sd ? $this->diskInfo($sd, $now) : null;
                $bulk["disks"][$i]["name"] = preg_replace('/^(ata|nvme|scsi|usb)-/', "", $d["id"]);
                if ($sd) $inPool[$sd["id"] ?? $d["id"]] = true;
            }
        }
        $others = [];
        foreach ($sm["disks"] as $id => $d) if (!isset($inPool[$id])) $others[] = $this->diskInfo($d, $now);
        return [
            "pools" => $pools, "others" => $others, "bulk" => $bulk,
            "smartAge" => $sm["time"] ? $this->duration(max(0, $now - $sm["time"])) : null,
        ];
    }

    /** Pool and disk issues (detail of ZFS states and SMART) for the issue list. */
    private function diskIssues(callable $add): void
    {
        $now = time();
        $sm = $this->smartData();
        $seen = [];
        foreach ($this->zpoolStatus() as $name => $p) {
            $rows = [];
            $this->vdevRows($p["vdevs"][$name] ?? [], 0, $sm["disks"], $now, $rows);
            $state = strval($p["state"] ?? "");
            $broken = array_filter($rows, fn($r) => $r["kind"] === "disk" && $r["state"] !== "ONLINE");
            if ($state !== "ONLINE") {
                $who = implode(", ", array_map(fn($r) => "{$r['name']} ({$r['stateText']})", $broken));
                $who = $who ? ": $who" : "";
                $txt = ($state === "DEGRADED")
                    ? $this->t("i_pool_degraded", ["pool" => $name, "who" => $who])
                    : $this->t("i_pool_state", ["pool" => $name, "state" => $this->zstate($state), "who" => $who]);
                $add("pool:$name:health", "bad", $txt);
            }
            foreach ($rows as $r) {
                if ($r["kind"] !== "disk" || $r["state"] !== "ONLINE") continue;
                if ($r["read"] + $r["write"] + $r["cksum"] > 0) {
                    $add("pool:$name:errors:{$r['path']}", "warn", $this->t("i_pool_errors", ["pool" => $name,
                        "disk" => $r["name"], "r" => $r["read"], "w" => $r["write"], "c" => $r["cksum"]]));
                }
            }
            if (intval($p["error_count"] ?? 0) > 0) $add("pool:$name:data", "bad", $this->t("i_pool_data", ["pool" => $name]));
            [$scan, $lvl] = $this->scanText($p["scan_stats"] ?? null, $now);
            if ($lvl === "warn") $add("pool:$name:scan", "warn", $this->t("i_pool_scan", ["pool" => $name, "scan" => $scan]));
            foreach ($rows as $r) {
                if (!$r["disk"]) continue;
                $seen[$r["disk"]["id"]] = true;
                foreach ($r["disk"]["notes"] as $n) {
                    if ($n["level"] !== "none") $add("smart:{$r['disk']['id']}:{$n['code']}", $n["level"], $this->t("i_disk_pool", ["disk" => $r["name"], "pool" => $name, "text" => $n["text"]]));
                }
            }
        }
        foreach ($sm["disks"] as $id => $d) {
            if (isset($seen[$id])) continue;
            [, $notes] = $this->diskAssess($d, $this->isSystemDisk($d));
            $short = preg_replace('/^(ata|nvme|scsi|usb)-/', "", $id);
            foreach ($notes as $n) {
                if ($n["level"] !== "none") $add("smart:$id:{$n['code']}", $n["level"], $this->t("i_disk", ["disk" => $short, "text" => $n["text"]]));
            }
        }
    }

    // ---- array tier, parity and backups (files written by omve and omve-nightly) -----------------

    private function jsonFile(string $f): array
    {
        return json_decode(@file_get_contents($f) ?: "{}", true) ?: [];
    }

    /** A folder is a mount when it sits on another device than its parent (stat only: no disk I/O). */
    private function isMount(string $dir): bool
    {
        $a = @stat($dir);
        $b = @stat(dirname($dir));
        return $a !== false && $b !== false && $a["dev"] !== $b["dev"];
    }

    /** Age text and level of a time: [text, level] with warn/bad limits in seconds. */
    private function ageLevel(int $ts, int $now, int $warn, int $bad): array
    {
        $age = max(0, $now - $ts);
        return [$this->duration($age), $age > $bad ? "bad" : ($age > $warn ? "warn" : "ok")];
    }

    /**
     * The array tier: its disks (present, mounted, space by statfs) and the parity state
     * (last sync, held, scrub, errors) with its level. Null without array.
     */
    private function bulkState(int $now): ?array
    {
        $c = $this->jsonFile(self::ARRAY_FILE);
        if (!$c) return null;
        $name = strval($c["name"] ?? "");
        $p = $this->jsonFile(self::NIGHTLY_FILE)["parity"] ?? [];
        $since = intval(@filemtime(self::ARRAY_FILE) ?: $now);
        $disks = [];
        foreach ($c["disks"] ?? [] as $d) {
            $id = strval($d["id"] ?? "");
            $dir = strval($d["dir"] ?? "");
            $present = $id !== "" && file_exists("/dev/disk/by-id/$id");
            $mounted = $present && $dir !== "" && $this->isMount($dir);
            $tot = $mounted ? floatval(@disk_total_space($dir)) : 0;
            $free = $mounted ? floatval(@disk_free_space($dir)) : 0;
            $disks[] = ["label" => strval($d["label"] ?? ""), "role" => strval($d["role"] ?? "data"), "id" => $id,
                "present" => $present, "mounted" => $mounted,
                "used" => $tot > 0 ? $this->bytes($tot - $free) : null, "size" => $tot > 0 ? $this->bytes($tot) : null,
                "pct" => $tot > 0 ? intval(round(($tot - $free) * 100 / $tot)) : null];
        }
        $res = strval($p["result"] ?? "");
        $last = intval($p["last_sync"] ?? 0);
        if ($last > 0) [$ago, $lvl] = $this->ageLevel($last, $now, self::SYNC_WARN, self::SYNC_BAD);
        else [$ago, $lvl] = ["", ($now - $since) > self::SYNC_WARN ? "warn" : "none"];
        $sync = ["result" => $res, "ago" => $ago, "level" => $lvl, "removed" => intval($p["removed"] ?? 0),
            "error" => strval($p["error"] ?? ""), "changes" => $p["changes"] ?? null,
            "text" => $last > 0 ? $this->t("sync_ok", ["ago" => $ago]) : $this->t("sync_never")];
        if ($res === "held") $sync["text"] = $this->t("sync_held", ["n" => $sync["removed"]]) . " · " . $sync["text"];
        if ($res === "failed") $sync["text"] = $this->t("sync_failed", ["error" => $sync["error"]]) . " · " . $sync["text"];
        $sc = $p["scrub"] ?? null;
        $scrub = $sc ? ["text" => ($sc["result"] ?? "") === "failed"
                ? $this->t("pscrub_failed", ["error" => strval($sc["error"] ?? "")])
                : $this->t("pscrub_ok", ["ago" => $this->duration(max(0, $now - intval($sc["last"] ?? $now)))]),
            "level" => ($sc["result"] ?? "") === "failed" ? "bad" : "ok"]
            : ["text" => $this->t("pscrub_never"), "level" => "none"];
        $ch = $p["changes"] ?? null;
        return ["name" => $name, "mountpoint" => strval($c["mountpoint"] ?? ""), "pool" => strval($c["pool"] ?? ""),
            "disks" => $disks, "sync" => $sync, "scrub" => $scrub, "errors" => intval($p["errors"] ?? 0),
            "changes" => $ch ? $this->t("sync_changes", ["a" => intval($ch["added"] ?? 0),
                "u" => intval($ch["updated"] ?? 0), "r" => intval($ch["removed"] ?? 0)]) : ""];
    }

    /** The nightly backups: last good one, archives, size, dumps, check. Null when off. */
    private function backupState(int $now): ?array
    {
        $conf = $this->jsonFile(self::NIGHTLY_CONF);
        if (empty($conf["backup"]["enabled"])) return null;
        $n = $this->jsonFile(self::NIGHTLY_FILE);
        $b = $n["backup"] ?? [];
        $since = intval(@filemtime(self::NIGHTLY_CONF) ?: $now);
        $lastOk = intval($b["last_ok"] ?? 0);
        if ($lastOk > 0) {
            [$ago, $lvl] = $this->ageLevel($lastOk, $now, self::BACKUP_BAD, self::BACKUP_BAD);
            $text = $this->t("bk_last_ok", ["ago" => $ago]);
        } else {
            [$ago, $lvl] = ["", ($now - $since) > self::BACKUP_BAD ? "bad" : "none"];
            $text = $this->t("bk_never");
        }
        $res = strval($b["result"] ?? "");
        if ($res === "failed") $lvl = "bad";
        $ck = $b["check"] ?? null;
        $dumps = [];
        foreach ($b["dumps"] ?? [] as $d) $dumps[] = ["name" => strval($d["name"] ?? ""), "ok" => !empty($d["ok"]),
            "error" => strval($d["error"] ?? "")];
        return ["text" => $text, "level" => $lvl, "result" => $res, "ago" => $ago, "error" => strval($b["error"] ?? ""),
            "warning" => strval($b["warning"] ?? ""), "running" => !empty($n["running"]),
            "archives" => intval($b["archives"] ?? 0),
            "repo" => isset($b["repo_size"]) ? $this->bytes(floatval($b["repo_size"])) : "—",
            "data" => isset($b["last"]["size"]) ? $this->bytes(floatval($b["last"]["size"])) : "—",
            "dumps" => $dumps,
            "check" => $ck ? (($ck["result"] ?? "") === "failed"
                ? $this->t("bk_check_failed", ["error" => strval($ck["error"] ?? "")])
                : $this->t("bk_check_ok", ["ago" => $this->duration(max(0, $now - intval($ck["last"] ?? $now)))]))
                : $this->t("bk_check_never"),
            "checkLevel" => $ck && ($ck["result"] ?? "") === "failed" ? "bad" : "ok"];
    }

    /** Issues of the array tier, the parity and the backups (spec 0.17 AC3). */
    private function nightlyIssues(callable $add): void
    {
        $now = time();
        $bk = $this->bulkState($now);
        if ($bk) {
            $n = $bk["name"];
            $snap = "/services/snapraid";
            foreach ($bk["disks"] as $d) {
                if (!$d["present"]) $add("bulk:$n:missing:{$d['label']}", "bad", $this->t("i_bulk_missing", ["name" => $n, "label" => $d["label"],
                    "disk" => preg_replace('/^(ata|nvme|scsi|usb)-/', "", $d["id"])]));
                elseif (!$d["mounted"]) $add("bulk:$n:unmounted:{$d['label']}", "bad", $this->t("i_bulk_unmounted", ["name" => $n, "label" => $d["label"]]));
            }
            $s = $bk["sync"];
            if ($s["result"] === "failed") $add("bulk:$n:sync-failed", "bad", $this->t("i_sync_failed", ["name" => $n, "error" => $s["error"]]), $snap, $this->t("open_snapraid"));
            if ($s["result"] === "held") $add("bulk:$n:sync-held", "bad", $this->t("i_sync_held", ["name" => $n, "n" => $s["removed"]]), $snap, $this->t("open_snapraid"));
            if ($s["ago"] !== "" && $s["level"] !== "ok") $add("bulk:$n:sync-old", $s["level"], $this->t("i_sync_old", ["name" => $n, "ago" => $s["ago"]]), $snap, $this->t("open_snapraid"));
            if ($s["ago"] === "" && $s["level"] === "warn") $add("bulk:$n:sync-never", "warn", $this->t("i_sync_never", ["name" => $n]), $snap, $this->t("open_snapraid"));
            if ($bk["errors"] > 0) $add("bulk:$n:errors", "bad", $this->t("i_parity_errors", ["name" => $n, "n" => $bk["errors"]]), $snap, $this->t("open_snapraid"));
            if ($bk["scrub"]["level"] === "bad") $add("bulk:$n:scrub", "bad", $this->t("i_pscrub_failed", ["name" => $n]), $snap, $this->t("open_snapraid"));
        }
        $b = $this->backupState($now);
        if ($b) {
            $borg = "/services/borgbackup/repos";
            if ($b["result"] === "failed") $add("backup:failed", "bad", $this->t("i_backup_failed", ["error" => $b["error"]]), $borg, $this->t("open_borg"));
            elseif ($b["ago"] !== "" && $b["level"] === "bad") $add("backup:old", "bad", $this->t("i_backup_old", ["ago" => $b["ago"]]), $borg, $this->t("open_borg"));
            elseif ($b["ago"] === "" && $b["level"] === "bad") $add("backup:never", "bad", $this->t("i_backup_never"));
            if ($b["result"] === "warning") $add("backup:warning", "warn", $this->t("i_backup_warning", ["warning" => $b["warning"]]), $borg, $this->t("open_borg"));
            foreach ($b["dumps"] as $d) {
                if (!$d["ok"]) $add("backup:dump:{$d['name']}", "bad", $this->t("i_dump_failed", ["name" => $d["name"],
                    "error" => $d["error"] === "stopped" ? $this->t("dump_stopped") : $d["error"]]));
            }
            if ($b["checkLevel"] === "bad") $add("backup:check", "bad", $this->t("i_check_failed"), $borg, $this->t("open_borg"));
        }
    }

    // ---- storage map (omve: /etc/omve/storage-map.json + the last check's result) ---------------

    /** Rows of the last check, keyed "id|path". */
    private function mapResult(): array
    {
        $out = [];
        foreach ($this->jsonFile(self::MAP_RESULT)["items"] ?? [] as $r) {
            $out[strval($r["id"] ?? "") . "|" . strval($r["path"] ?? "")] = $r;
        }
        return $out;
    }

    /** "system disk", "fast pool", "hard disks (vault-d2)", "other (/dev/sdh1)" in the request's language. */
    private function placeText(string $kind, string $label): string
    {
        $key = ["system" => "where_system", "fast" => "where_fast", "hdd" => "where_hdd"][$kind] ?? "where_other";
        $txt = $this->t($key, ["what" => str_starts_with($kind, "other:") ? substr($kind, 6) : $kind]);
        return $txt . ($label !== "" ? " ($label)" : "");
    }

    /** A thing in the wrong place is red (mailed by omve-alert): one issue per item. */
    private function mapIssues(callable $add): void
    {
        $seen = [];
        foreach ($this->mapResult() as $r) {
            $id = strval($r["id"] ?? "");
            if (($r["state"] ?? "") !== "wrong" || isset($seen[$id])) continue;
            $seen[$id] = true;
            $add("map:$id", "bad", $this->t("i_map_wrong", ["name" => $id, "path" => strval($r["path"] ?? ""),
                "found" => $this->placeText(strval($r["found"] ?? ""), strval($r["label"] ?? "")),
                "expect" => $this->placeText(strval($r["expect"] ?? ""), "")]));
        }
    }

    /** The storage map for the Discos tab: every path with its place, state and protection, the
     *  last check, and the last good copies (image from sysDisk(), Borg and parity from nightly.json). */
    public function getStorageMap($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        if (!empty($params)) $this->validateMethodParams($params, "rpc.omve.lang");
        $this->useLang($params["lang"] ?? null);
        $exp = $this->jsonFile(self::MAP_FILE);
        $res = $this->jsonFile(self::MAP_RESULT);
        $found = $this->mapResult();
        $rows = [];
        foreach ($exp["items"] ?? [] as $it) {
            foreach ($it["paths"] ?? [] as $p) {
                $r = $found[$it["id"] . "|" . $p["path"]] ?? [];
                $rows[] = ["id" => strval($it["id"]), "path" => strval($p["path"]), "expect" => strval($p["expect"]),
                    "found" => strval($r["found"] ?? ""), "label" => strval($r["label"] ?? ""),
                    "state" => strval($r["state"] ?? "unknown"), "protection" => array_values($it["protection"] ?? [])];
            }
        }
        $conf = $this->jsonFile(self::NIGHTLY_CONF);
        $n = $this->jsonFile(self::NIGHTLY_FILE);
        $img = $this->sysDisk()["image"];
        return ["rows" => $rows, "fast" => strval($exp["fast_pool"] ?? ""), "hdd" => strval($exp["hdd_pool"] ?? $exp["array"] ?? ""),
            "checked" => intval($res["checked"] ?? 0), "by" => strval($res["by"] ?? ""),
            "time" => time(), "image" => $img["state"] === "none" ? null : intval($img["last"]),
            "borg" => empty($conf["backup"]["enabled"]) ? null : intval($n["backup"]["last_ok"] ?? 0),
            "parity" => empty($conf["parity"]["enabled"]) ? null : intval($n["parity"]["last_sync"] ?? 0)];
    }

    // ---- history: CPU and network (OMV's own collectd statistics) -----------------------------

    /** `rrdtool xport` as [[timestamp, value|null], ...] (at most $rows points). */
    private function xport(array $defs, string $what, int $secs, int $rows = 360): array
    {
        $argv = array_merge(["rrdtool", "xport", "--json", "--daemon", self::RRD_SOCK, "--start", "-$secs",
            "--end", "now", "--maxrows", strval($rows)], $defs, ["XPORT:$what"]);
        $j = json_decode(implode("\n", $this->run($argv)), true);
        if (!$j || !isset($j["meta"], $j["data"])) return [];
        $t = intval($j["meta"]["start"]);
        $step = max(1, intval($j["meta"]["step"]));
        $out = [];
        foreach ($j["data"] as $row) {
            $v = $row[0] ?? null;
            $out[] = [$t, is_numeric($v) ? round(floatval($v), 1) : null];
            $t += $step;
        }
        return $out;
    }

    /** CPU use in % of the whole CPU (all threads), from collectd's per-thread idle and wait. */
    private function cpuHistory(int $secs): array
    {
        $dirs = glob(self::COLLECTD . "/cpu-[0-9]*", GLOB_ONLYDIR) ?: [];
        if (!$dirs) return [];
        $defs = [];
        $sum = [];
        foreach ($dirs as $i => $d) {
            $defs[] = "DEF:i$i=$d/cpu-idle.rrd:value:AVERAGE";
            $defs[] = "DEF:w$i=$d/cpu-wait.rrd:value:AVERAGE";
            $sum[] = "i$i,w$i,+";
        }
        // busy = 100 - (idle + wait) per thread, averaged over the threads, kept within 0..100.
        $rpn = implode(",", $sum) . str_repeat(",+", count($dirs) - 1) . "," . count($dirs) . ",/";
        $defs[] = "CDEF:busy=100,$rpn,-,0,MAX,100,MIN";
        return $this->xport($defs, "busy", $secs);
    }

    /**
     * Network traffic of the server's interfaces (as OMV's collectd records them, without "lo"):
     * [[time, sent bytes/s, received bytes/s], ...].
     */
    private function netHistory(int $secs): array
    {
        $dirs = array_values(array_filter(glob(self::COLLECTD . "/interface-*", GLOB_ONLYDIR) ?: [],
            fn($d) => basename($d) !== "interface-lo" && is_file("$d/if_octets.rrd")));
        if (!$dirs) return [];
        $defs = [];
        $tx = [];
        $rx = [];
        foreach ($dirs as $i => $d) {
            $defs[] = "DEF:t$i=$d/if_octets.rrd:tx:AVERAGE";
            $defs[] = "DEF:r$i=$d/if_octets.rrd:rx:AVERAGE";
            $tx[] = "t$i";
            $rx[] = "r$i";
        }
        $sum = fn(array $v) => implode(",", $v) . str_repeat(",+", count($v) - 1);
        $defs[] = "CDEF:tx=" . $sum($tx);
        $defs[] = "CDEF:rx=" . $sum($rx);
        $argv = array_merge(["rrdtool", "xport", "--json", "--daemon", self::RRD_SOCK, "--start", "-$secs",
            "--end", "now", "--maxrows", "360"], $defs, ["XPORT:tx", "XPORT:rx"]);
        $j = json_decode(implode("\n", $this->run($argv)), true);
        if (!$j || !isset($j["meta"], $j["data"])) return [];
        $t = intval($j["meta"]["start"]);
        $step = max(1, intval($j["meta"]["step"]));
        $out = [];
        foreach ($j["data"] as $row) {
            $out[] = [$t, is_numeric($row[0] ?? null) ? round(floatval($row[0])) : null,
                is_numeric($row[1] ?? null) ? round(floatval($row[1])) : null];
            $t += $step;
        }
        return $out;
    }

    /** Charts for the page: CPU use and network traffic over 1 h, 24 h or 7 days. */
    public function getHistory($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $this->validateMethodParams($params, "rpc.omve.gethistory");
        $secs = ["1h" => 3600, "24h" => 86400, "7d" => 604800][$params["range"]];
        return ["range" => $params["range"], "cpu" => $this->cpuHistory($secs), "net" => $this->netHistory($secs)];
    }

    /** Lines of one events file (.jsonl or .jsonl.gz) newer than $since, as arrays. */
    private function readEvents(string $path, int $since): array
    {
        $out = [];
        $fh = @fopen((str_ends_with($path, ".gz") ? "compress.zlib://" : "") . $path, "r");
        if (!$fh) return $out;
        while (($line = fgets($fh)) !== false) {
            $e = json_decode($line, true);
            if (is_array($e) && intval($e["ts"] ?? 0) >= $since) $out[] = $e;
        }
        fclose($fh);
        return $out;
    }

    /** Event history for the "Eventos" view (written by omve-events): the last 1, 7 or 30 days,
     *  newest first, at most EVENTS_MAX. store: ok (in the events folder) | spool (the folder
     *  /var/lib/omve/events is missing) | none (no events.conf yet: omve apply not run). */
    public function getEvents($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $this->validateMethodParams($params, "rpc.omve.getevents");
        $now = time();
        $since = $now - intval($params["days"]) * 86400;
        $conf = ["DIR" => "", "KEEP_MONTHS" => "12"];
        foreach (@file(self::EVENTS_CONF, FILE_IGNORE_NEW_LINES) ?: [] as $line) {
            [$k, $v] = array_pad(explode("=", $line, 2), 2, "");
            if (array_key_exists($k, $conf)) $conf[$k] = trim($v);
        }
        $state = json_decode(@file_get_contents(self::EVENTS_STATE) ?: "{}", true) ?: [];
        $events = [];
        $dir = $conf["DIR"];
        if ($dir !== "" && is_dir($dir)) {
            for ($m = strtotime(date("Y-m-01", $since)); $m <= $now; $m = strtotime("+1 month", $m)) {
                foreach ([".jsonl", ".jsonl.gz"] as $ext) {
                    $f = $dir . "/" . date("Y-m", $m) . $ext;
                    if (is_file($f)) $events = array_merge($events, $this->readEvents($f, $since));
                }
            }
        }
        if (is_file(self::EVENTS_SPOOL)) $events = array_merge($events, $this->readEvents(self::EVENTS_SPOOL, $since));
        usort($events, fn($a, $b) => intval($b["ts"] ?? 0) <=> intval($a["ts"] ?? 0));
        return [
            "events" => array_slice($events, 0, self::EVENTS_MAX),
            "store" => $dir === "" ? "none" : ($state["store"] ?? "ok"),
            "lastRun" => intval($state["last_run"] ?? 0),
            "keepMonths" => intval($conf["KEEP_MONTHS"]),
            "acks" => $this->eventAcks(),
            "time" => $now,
        ];
    }

    // ---- data ----------------------------------------------------------------------------

    /** Everything the OMVE page needs, in one call. */
    /** Model, serial, size and /dev path of a whole disk, or null. */
    private function diskId(string $dev): ?array
    {
        $j = json_decode(implode("", $this->run(["lsblk", "-J", "-d", "-b", "-o", "NAME,MODEL,SERIAL,SIZE", $dev])), true);
        $d = $j["blockdevices"][0] ?? null;
        if (!$d) return null;
        return ["model" => trim(strval($d["model"] ?? "")), "serial" => trim(strval($d["serial"] ?? "")),
            "size" => $this->bytes(floatval($d["size"] ?? 0)), "dev" => "/dev/" . $d["name"]];
    }

    /**
     * System disk and its weekly image (OMV's backup plugin, set up by OMVE: health.system_backup;
     * timer omve-sysbackup). Read from the plugin's own settings and folder: image sets are the
     * files backup-omv-<date>_<time>.* in <shared folder>/omvbackup. "state": ok, running, failed
     * (last run, until a reboot), stale (newest image older than 9 days), pending (none yet,
     * first run still to come) or none (no image is set up).
     */
    private function sysDisk(): array
    {
        $root = trim($this->run(["findmnt", "-no", "SOURCE", "/"])[0] ?? "");
        $pk = $root ? trim($this->run(["lsblk", "-no", "PKNAME", $root])[0] ?? "") : "";
        $main = $pk ? $this->diskId("/dev/$pk") : null;
        $img = ["state" => "none", "method" => "", "keep" => 0, "count" => 0, "last" => 0, "next" => 0, "share" => ""];
        try {
            $cfg = \OMV\Config\Database::getInstance()->get("conf.system.backup");
            $ref = strval($cfg->get("sharedfolderref"));
            if ($ref !== "" && file_exists("/etc/systemd/system/omve-sysbackup.timer")) {
                $sf = \OMV\Config\Database::getInstance()->get("conf.system.sharedfolder", $ref);
                $dir = rtrim(strval(\OMV\Rpc\Rpc::call("ShareMgmt", "getPath", ["uuid" => $ref],
                    $this->getAdminContext())), "/") . "/omvbackup";
                $sets = [];
                foreach (glob("$dir/backup-omv-*") ?: [] as $f) {
                    if (preg_match('/^backup-omv-(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})\./', basename($f), $m)) {
                        $sets[$m[1] . " " . $m[2] . ":" . $m[3] . ":" . $m[4]] = true;
                    }
                }
                krsort($sets);
                $show = [];   // the service's state and result, the timer's next run (one call each)
                foreach ([["omve-sysbackup.service", "ActiveState,Result"], ["omve-sysbackup.timer", "NextElapseUSecRealtime"]] as [$u, $p]) {
                    foreach ($this->run(["systemctl", "show", $u, "-p", $p]) as $l) {
                        if (preg_match('/^(\w+)=(.*)$/', $l, $m) && $m[2] !== "") $show[$m[1]] = $m[2];
                    }
                }
                $running = ($show["ActiveState"] ?? "") === "activating";
                $keys = array_keys($sets);
                if ($running && $keys) array_shift($keys);   // the newest set is still being written
                $last = $keys ? intval(strtotime($keys[0])) : 0;
                $next = isset($show["NextElapseUSecRealtime"]) ? intval(strtotime($show["NextElapseUSecRealtime"])) : 0;
                $state = $running ? "running" : ((($show["Result"] ?? "success") !== "success") ? "failed"
                    : ($last === 0 ? "pending" : ((time() - $last > 9 * 86400) ? "stale" : "ok")));
                $img = ["state" => $state, "method" => strval($cfg->get("method")), "keep" => intval($cfg->get("keep")),
                    "count" => count($keys), "last" => $last, "next" => $next, "share" => strval($sf->get("name"))];
            }
        } catch (\Throwable $e) {
            // backup plugin not installed or not set up: "none"
        }
        return ["main" => $main, "image" => $img];
    }

    /** True when a smart.json entry is the system disk (its dev = sysDisk()["main"]["dev"];
     *  remembered for 10 s so one request asks lsblk once). */
    private function isSystemDisk(array $d): bool
    {
        if ($this->sysDev === null || time() - $this->sysDevAt > 10) {
            $this->sysDev = strval($this->sysDisk()["main"]["dev"] ?? "");
            $this->sysDevAt = time();
        }
        return $this->sysDev !== "" && strval($d["dev"] ?? "") === $this->sysDev;
    }

    /** Issues of the system disk's weekly image (it replaces a second system disk). */
    private function imageIssues(array $sd, callable $add): void
    {
        $i = $sd["image"];
        if ($i["state"] === "none") $add("sys:image:none", "warn", $this->t("i_image_none"));
        elseif ($i["state"] === "failed") $add("sys:image:failed", "bad", $this->t("i_image_failed"));
        elseif ($i["state"] === "stale") $add("sys:image:stale", "bad", $this->t("i_image_stale", ["ago" => $this->duration(time() - $i["last"])]));
    }

    public function getOverview($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        if (!empty($params)) $this->validateMethodParams($params, "rpc.omve.lang");
        $this->useLang($params["lang"] ?? null);
        $info = $this->sysInfo();
        $containers = $this->getContainers([], $context);
        $vms = $this->getVms([], $context);
        $storage = $this->getStorage([], $context);
        $sys = $this->sysDisk();
        [$issues, $hidden] = $this->issues($info, $containers, $vms, $storage, true, $sys);
        return [
            "hostname" => strval($info["hostname"] ?? gethostname()),
            "time" => time(),
            "issues" => $issues,
            "hidden" => $hidden,
            "server" => $this->serverTiles($info, $issues),
            "containers" => $containers,
            "vms" => $vms,
            "docker" => file_exists("/usr/bin/docker"),   // containers card/events only with Docker (docker.enabled: false installs none)
            "virt" => file_exists("/usr/bin/virsh"),   // VM card only with libvirt (virtualization.enabled: false installs none)
            "storage" => $storage,
            "system" => $sys,
            "backup" => $this->backupState(time()),   // Borg card, shown after the system disk
            // Who is logged in, as OMV's own login returns it: the page hands it to the OMV tabs
            // it opens (OMV's web UI keeps it per browser tab). Only admins reach this method.
            "session" => [
                "username" => strval($context["username"] ?? ""),
                "permissions" => ["role" => "admin"],
            ],
        ];
    }

    /** Red issues only (dismissal never hides them), for the e-mail alerts. */
    public function getAlerts($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $this->useLang(null);
        $info = $this->sysInfo();
        [$issues] = $this->issues($info, $this->getContainers([], $context), $this->getVms([], $context),
            $this->getStorage([], $context), false);
        return [
            "hostname" => strval($info["hostname"] ?? gethostname()),
            "issues" => array_values(array_filter($issues, fn($i) => $i["level"] === "bad")),
        ];
    }

    /** Tiles for the "SpyTower · Estado" card of the OMV dashboard. */
    public function getServer($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $this->useLang(null);
        $info = $this->sysInfo();
        [$issues] = $this->issues($info, $this->getContainers([], $context), $this->getVms([], $context),
            $this->getStorage([], $context), false);
        $tiles = $this->serverTiles($info, $issues);
        // On the OMV dashboard the "Estado" tile opens SpyTower in a new tab (OMV's externalRedirect).
        foreach ($tiles as &$t) {
            if ($t["id"] === "state") $t["url"] = "/externalRedirect/%2Fspytower%2F";
        }
        unset($t);
        return $tiles;
    }

    /**
     * Issues in plain words, red first: [visible issues, number hidden by the user].
     * Each issue: id (stable while the problem lasts), level, text. With $prune, dismissals of
     * problems that are gone are forgotten, so a problem that comes back shows up again.
     */
    private function issues(array $info, array $containers, array $vms, array $storage, bool $prune, ?array $sys = null): array
    {
        $all = [];
        $add = function (string $id, string $level, string $text, string $url = "", string $linkText = "") use (&$all) {
            $all[] = ["id" => $id, "level" => $level, "text" => $text, "url" => $url, "linkText" => $linkText];
        };
        foreach ($containers as $c) {
            $n = $c["name"];
            if ($c["state"] === "running" && $c["health"] === "unhealthy") {
                $add("container:$n:unhealthy", "bad", $this->t("i_c_unhealthy", ["n" => $n]));
            } elseif ($c["state"] === "restarting") {
                $add("container:$n:restarting", "bad", $this->t("i_c_restarting", ["n" => $n]));
            } elseif ($c["state"] !== "running" && $c["critical"]) {
                $add("container:$n:down", "bad", $this->t("i_c_down", ["n" => $n]));
            } elseif ($c["state"] === "running" && $c["health"] === "starting") {
                $add("container:$n:starting", "warn", $this->t("i_c_starting", ["n" => $n]));
            }
        }
        $vmState = ["shut off" => $this->t("vm_shutoff"), "paused" => $this->t("vm_paused"), "crashed" => $this->t("vm_crashed")];
        foreach ($vms as $v) {
            $n = $v["name"];
            $st = $vmState[$v["state"]] ?? $v["state"];
            if ($v["state"] === "crashed") $add("vm:$n:crashed", "bad", $this->t("i_vm_crashed", ["n" => $n]));
            elseif ($v["state"] !== "running" && $v["critical"]) $add("vm:$n:down", "bad", $this->t("i_vm_down", ["n" => $n, "state" => $st]));
        }
        // Pools: state, disk errors, scrub and SMART (detail in diskIssues); here only the space.
        $this->diskIssues($add);
        $this->nightlyIssues($add);
        $this->mapIssues($add);
        foreach ($storage as $d) {
            $n = $d["name"];
            if ($n !== "Root" && $d["health"] !== "ONLINE") continue;   // already reported above
            if ($d["level"] === "bad") $add("disk:$n:full", "bad", $this->t("i_full", ["n" => $n, "pct" => $d["pct"]]));
            elseif ($d["level"] === "warn") $add("disk:$n:filling", "warn", $this->t("i_filling", ["n" => $n, "pct" => $d["pct"]]));
        }
        $this->imageIssues($sys ?? $this->sysDisk(), $add);
        // Container image updates (omve-update): failed automatic updates are red; new versions
        // of containers not updated automatically are yellow.
        $u = json_decode(@file_get_contents("/var/lib/omve/updates.json") ?: "{}", true) ?: [];
        foreach ($u["failed"] ?? [] as $f) {
            if ($f["rolled_back"] ?? false) {   // back on the previous version by itself: working
                $add("update:{$f['stack']}:failed", "warn", $this->t("i_upd_rolled_back", ["stack" => $f["stack"]]));
            } else {
                $add("update:{$f['stack']}:failed", "bad", $this->t("i_upd_failed", ["stack" => $f["stack"], "snap" => $f["snapshot"]]));
            }
        }
        $manual = array_values(array_unique(array_column(array_filter($u["available"] ?? [], fn($a) => ($a["policy"] ?? "notify") !== "auto"), "name")));
        if ($manual) $add("update:images", "warn", $this->t("i_upd_images", ["list" => implode(", ", $manual)]));

        $upd = intval($info["availablePkgUpdates"] ?? 0);
        if ($upd > 0) $add("system:updates", "warn", $this->t(($upd === 1) ? "i_sys_update" : "i_sys_updates", ["n" => $upd]),
            "/system/updatemgmt/updates", $this->t("update_omv"));
        if (!empty($info["rebootRequired"])) $add("system:reboot", "warn", $this->t("i_reboot"));

        $conf = $this->loadConf();
        $ids = array_column($all, "id");
        if ($prune) {
            $kept = array_values(array_intersect($conf["dismissed"], $ids));
            if ($kept !== array_values($conf["dismissed"])) {
                $conf["dismissed"] = $kept;
                $this->saveConf($conf);
            }
        }
        // Only yellow issues can be hidden: red ones always stay visible.
        $visible = array_values(array_filter($all, fn($i) => $i["level"] === "bad" || !in_array($i["id"], $conf["dismissed"])));
        usort($visible, fn($a, $b) => ($a["level"] === "bad" ? 0 : 1) <=> ($b["level"] === "bad" ? 0 : 1));
        return [$visible, count($all) - count($visible)];
    }

    /**
     * A tile made of parts shown side by side ([label, value, level, detail?], e.g. CPU | GPU).
     * value/short/detail join the parts for the OMV dashboard; the level is the worst part.
     */
    private function partsTile(array &$tiles, string $id, string $label, array $parts): void
    {
        $level = array_reduce($parts, fn($l, $p) => $this->worst($l, $p["level"]), "none");
        $join = fn(string $sep) => implode($sep, array_map(fn($p) => "{$p['label']} {$p['value']}", $parts));
        $one = count($parts) === 1 && $parts[0]["label"] === $label;
        $tiles[] = ["id" => $id, "label" => $label, "value" => $one ? $parts[0]["value"] : $join(" | "),
            "short" => $join(" · "), "level" => $level, "url" => "", "parts" => $parts,
            "detail" => implode(" · ", array_filter(array_map(fn($p) => $p["detail"] ?? "{$p['label']}: {$p['value']}", $parts)))];
    }

    /**
     * Server tiles: id (stable), label, value, short (compact text for the OMV dashboard), level,
     * url, detail (tooltip; the state tile lists the visible issues).
     */
    private function serverTiles(array $info, array $issues): array
    {
        $tiles = [];
        $tile = function (string $id, string $label, string $value, string $short, string $level, string $url = "", string $detail = "") use (&$tiles) {
            $tiles[] = ["id" => $id, "label" => $label, "value" => $value, "short" => $short, "level" => $level, "url" => $url,
                "detail" => ($detail !== "") ? $detail : "$label: $value"];
        };
        $bad = count(array_filter($issues, fn($i) => $i["level"] === "bad"));
        $warn = count($issues) - $bad;
        $state = $this->t($bad ? "st_bad" : ($warn ? "st_warn" : "st_ok"));
        $tile("state", $this->t("t_state"), $state, $state, $bad ? "bad" : ($warn ? "warn" : "ok"), "",
            $issues ? implode(" · ", array_column($issues, "text")) : $this->t("all_fine"));

        // Live meters: green < yellow < orange < red. First tile: CPU | integrated GPU | Temp
        // (one temperature: CPU and integrated GPU are the same chip).
        $gpus = $this->gpus();
        $cpu = floatval($info["cpuUtilization"] ?? 0);
        $first = [["label" => "CPU", "value" => sprintf("%d %%", round($cpu)), "level" => $this->meterLevel($cpu, 60, 75, 90)]];
        foreach (array_filter($gpus, fn($g) => $g[3]) as $g) {
            $first[] = ["label" => "GPU", "value" => sprintf("%d %%", round($g[1])), "level" => $this->meterLevel($g[1], 60, 75, 90)];
            break;   // a computer has one integrated GPU
        }
        $t = $this->cpuTemperature();
        $first[] = ["label" => "Temp", "value" => ($t === null) ? "—" : sprintf("%d °C", round($t)), "level" => $this->meterLevel($t, 60, 70, 85)];
        $this->partsTile($tiles, "cpu", "CPU", $first);

        // Second tile, only with dedicated GPUs: one GPU | Temp. The busiest one the host can read
        // (ties: the lowest number); "in VM" in grey only when all are passed through to VMs.
        $ded = array_values(array_filter($gpus, fn($g) => !$g[3]));
        if ($ded) {
            $n = count($ded);
            $name = fn(int $i) => ($n === 1) ? "GPU" : "GPU$i";
            $all = implode(" · ", array_map(fn($i, $g) => $name($i) . " " . ($g[4] ? $this->t("gpu_vm")
                : sprintf("%d %%", round($g[1])) . (($g[2] !== null) ? sprintf(" · %d °C", round($g[2])) : "")), array_keys($ded), $ded));
            $best = null;
            foreach ($ded as $i => $g) {
                if (!$g[4] && ($best === null || $g[1] > $ded[$best][1])) $best = $i;
            }
            $label = ($n === 1) ? "GPU" : (($best === null) ? "GPU" : "GPU$best") . " ($n)";
            if ($best === null) {
                $parts = [["label" => $label, "value" => $this->t("gpu_vm"), "level" => "idle", "detail" => $all]];
            } else {
                $g = $ded[$best];
                $parts = [["label" => $label, "value" => sprintf("%d %%", round($g[1])), "level" => $this->meterLevel($g[1], 60, 75, 90), "detail" => $all],
                    ["label" => "Temp", "value" => ($g[2] === null) ? "—" : sprintf("%d °C", round($g[2])), "level" => $this->meterLevel($g[2], 60, 70, 85), "detail" => ""]];
            }
            $this->partsTile($tiles, "gpu", "GPU", $parts);
        }

        // RAM without the ZFS cache (ARC): Linux counts the ARC as used memory, but ZFS gives it
        // back when programs need it. ZRAM and ARC (as a share of the RAM) share the RAM tile.
        $memTotal = floatval($info["memTotal"] ?? 0);
        $arc = $this->arc();
        $memUsed = max(0, floatval($info["memUsed"] ?? 0) - ($arc[0] ?? 0));
        $memPct = $memTotal > 0 ? $memUsed * 100 / $memTotal : 0;
        $ram = [["label" => "RAM", "value" => sprintf("%d %%", round($memPct)), "level" => $this->meterLevel($memPct, 70, 80, 90),
            "detail" => $this->t("ram_detail", ["used" => $this->bytes($memUsed), "total" => $this->bytes($memTotal)])]];
        $z = $this->zram();
        if ($z !== null) {
            $zPct = $z[1] > 0 ? $z[0] * 100 / $z[1] : 0;
            $zv = sprintf("%d %%%s", round($zPct), $z[3] ? sprintf(" · x%.1f", $z[3]) : "");
            $ram[] = ["label" => "ZRAM", "value" => $zv, "level" => $this->meterLevel($zPct, 50, 70, 90), "detail" => "ZRAM $zv"];
        }
        if ($arc !== null && $memTotal > 0) {   // a cache: never a warning, so no colour
            $ap = round($arc[0] * 100 / $memTotal);
            $ram[] = ["label" => "ARC", "value" => "$ap %", "level" => "none",
                "detail" => $this->t("arc_detail", ["size" => $this->bytes($arc[0]), "pct" => $ap, "max" => $this->bytes($arc[1])])];
        }
        $this->partsTile($tiles, "ram", "RAM", $ram);

        [$up, $down] = $this->netRate();
        $this->partsTile($tiles, "net", $this->t("network"), [
            ["label" => "▲ " . $this->t("up_short"), "value" => $this->rate($up), "level" => "none"],
            ["label" => "▼ " . $this->t("down_short"), "value" => $this->rate($down), "level" => "none"]]);

        $upd = intval($info["availablePkgUpdates"] ?? 0);
        $tile("updates", $this->t("t_updates"), ($upd === 0) ? $this->t("up_to_date") : $this->t(($upd === 1) ? "n_package" : "n_packages", ["n" => $upd]),
            ($upd === 0) ? $this->t("up_to_date") : $this->t("n_upd_short", ["n" => $upd]), ($upd === 0) ? "ok" : "warn", "/system/updatemgmt/updates");
        if (!empty($info["rebootRequired"])) $tile("reboot", $this->t("t_reboot"), $this->t("reboot_pending"), $this->t("reboot_short"), "warn");

        $up = intval(floatval(explode(" ", trim(@file_get_contents("/proc/uptime") ?: "0"))[0]));
        $tile("uptime", $this->t("t_uptime"), $this->duration($up), $this->duration($up), "none");
        $tile("omv", "OMV", preg_replace('/\s*\(.*\)$/', "", strval($info["version"] ?? "—")), "", "none");
        if (($info["omve"] ?? "") !== "") $tile("omve", "OMVE", strval($info["omve"]), "", "none");
        $tile("kernel", "Kernel", preg_replace('/^Linux\s+/', "", strval($info["kernel"] ?? "—")), "", "none");
        return $tiles;
    }

    /**
     * docker stats ("CPU %" and memory per container). The command takes ~2 s, so it never runs
     * inside a request: when the last reading is older than STATS_TTL a new one starts in the
     * background (one at a time) and this request uses the last one.
     */
    private function dockerStats(): array
    {
        $raw = self::STATS_CACHE;
        $age = is_file($raw) ? time() - filemtime($raw) : PHP_INT_MAX;
        if ($age >= self::STATS_TTL) {
            @mkdir(dirname($raw), 0700, true);
            $cmd = sprintf("flock -n %s sh -c %s > /dev/null 2>&1 &", escapeshellarg("$raw.lock"),
                escapeshellarg("docker stats --no-stream --format '{{json .}}' > $raw.tmp && mv $raw.tmp $raw"));
            exec($cmd);
        }
        $stats = [];
        foreach (@file($raw, FILE_IGNORE_NEW_LINES) ?: [] as $l) {
            $j = json_decode($l, true);
            if (!$j) continue;
            $stats[$j["Name"]] = ["cpu" => $j["CPUPerc"], "mem" => explode(" / ", $j["MemUsage"])[0]];
        }
        return $stats;
    }

    /** Containers with state, health, autostart, critical flag, uptime and usage. */
    public function getContainers($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $ids = $this->run(["docker", "ps", "-aq"]);
        if (empty($ids)) return [];
        $inspect = json_decode(implode("\n", $this->run(array_merge(["docker", "inspect"], $ids))), true) ?: [];
        $stats = $this->dockerStats();
        $marked = $this->loadConf()["critical"]["container"];
        $result = [];
        foreach ($inspect as $c) {
            $name = ltrim($c["Name"] ?? "", "/");
            $state = $c["State"]["Status"] ?? "unknown";
            $health = $c["State"]["Health"]["Status"] ?? "none";
            $policy = $c["HostConfig"]["RestartPolicy"]["Name"] ?? "no";
            $byLabel = in_array(strtolower(strval($c["Config"]["Labels"][self::CRITICAL_LABEL] ?? "")), ["true", "1", "yes"]);
            $critical = $marked[$name] ?? $byLabel;
            if ($state === "running") {
                $level = ($health === "unhealthy") ? "bad" : (($health === "starting") ? "warn" : "ok");
            } elseif ($state === "restarting") {
                $level = "bad";
            } else {
                $level = $critical ? "bad" : "off";
            }
            $since = "—";
            if ($state === "running" && !empty($c["State"]["StartedAt"])) {
                $since = $this->duration(max(0, time() - strtotime($c["State"]["StartedAt"])));
            }
            $result[] = [
                "name" => $name, "state" => $state, "health" => $health, "level" => $level,
                "critical" => $critical, "criticalByLabel" => $byLabel,
                "autostart" => !in_array($policy, ["", "no"]), "since" => $since,
                "cpu" => $stats[$name]["cpu"] ?? "—", "mem" => $stats[$name]["mem"] ?? "—",
                "image" => $c["Config"]["Image"] ?? "",
            ];
        }
        usort($result, fn($a, $b) => strcmp($a["name"], $b["name"]));
        return $result;
    }

    /** Virtual machines from libvirt, with the critical flag. */
    public function getVms($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $marked = $this->loadConf()["critical"]["vm"];
        $result = [];
        foreach ($this->run(["virsh", "-c", "qemu:///system", "list", "--all", "--name"]) as $name) {
            $name = trim($name);
            if ($name === "") continue;
            $info = [];
            foreach ($this->run(["virsh", "-c", "qemu:///system", "dominfo", $name]) as $l) {
                [$k, $v] = array_map("trim", explode(":", $l, 2) + [1 => ""]);
                $info[$k] = $v;
            }
            $state = $info["State"] ?? "unknown";
            $critical = $marked[$name] ?? false;
            if ($state === "running") $level = "ok";
            elseif ($state === "crashed" || $critical) $level = "bad";
            elseif ($state === "paused") $level = "warn";
            else $level = "off";
            $result[] = ["name" => $name, "state" => $state, "autostart" => ($info["Autostart"] ?? "") === "enable",
                "critical" => $critical, "level" => $level, "vcpus" => intval($info["CPU(s)"] ?? 0),
                "mem" => $this->bytes(floatval(preg_replace('/\D/', "", $info["Max memory"] ?? "0")) * 1024)];
        }
        return $result;
    }

    /** Root filesystem + ZFS pools with real usage and health. */
    public function getStorage($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $result = [];
        $df = $this->run(["df", "-B1", "--output=used,size,fstype", "/"]);
        if (isset($df[1])) {
            [$used, $size, $fs] = preg_split('/\s+/', trim($df[1]));
            $pct = $size > 0 ? $used * 100 / $size : 0;
            $result[] = ["name" => "Root", "pct" => intval(round($pct)), "used" => $this->bytes($used),
                "size" => $this->bytes($size), "health" => $fs, "level" => $this->pctLevel($pct, 80, 90)];
        }
        foreach ($this->run(["zpool", "list", "-Hp", "-o", "name,alloc,size,health"]) as $l) {
            [$name, $alloc, $size, $health] = preg_split('/\t/', $l);
            $pct = $size > 0 ? $alloc * 100 / $size : 0;
            $level = ($health !== "ONLINE") ? "bad" : $this->pctLevel($pct, 80, 90);
            $result[] = ["name" => $name, "pct" => intval(round($pct)), "used" => $this->bytes($alloc),
                "size" => $this->bytes($size), "health" => $health, "level" => $level];
        }
        // array: the MergerFS total (statfs of the pool: MergerFS asks each disk, none wakes up).
        $c = $this->jsonFile(self::ARRAY_FILE);
        if ($c && $this->isMount(strval($c["pool"] ?? "")) ) {
            $tot = floatval(@disk_total_space($c["pool"]));
            $free = floatval(@disk_free_space($c["pool"]));
            $pct = $tot > 0 ? ($tot - $free) * 100 / $tot : 0;
            $all = true;
            foreach ($c["disks"] ?? [] as $d) if (!$this->isMount(strval($d["dir"] ?? ""))) $all = false;
            $result[] = ["name" => strval($c["name"]), "pct" => intval(round($pct)), "used" => $this->bytes($tot - $free),
                "size" => $this->bytes($tot), "health" => $all ? "ONLINE" : "DEGRADED",
                "level" => $all ? $this->pctLevel($pct, 80, 90) : "bad"];
        }
        return $result;
    }

    // ---- settings ------------------------------------------------------------------------

    /** Mark or unmark a container or VM as critical (must always be running). */
    public function setCritical($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $this->validateMethodParams($params, "rpc.omve.setcritical");
        $conf = $this->loadConf();
        $conf["critical"][$params["kind"]][$params["name"]] = (bool) $params["critical"];
        ksort($conf["critical"][$params["kind"]]);
        $this->saveConf($conf);
        return true;
    }

    /** Hide an issue until the problem goes away. */
    public function dismissIssue($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $this->validateMethodParams($params, "rpc.omve.dismississue");
        $conf = $this->loadConf();
        if (!in_array($params["id"], $conf["dismissed"])) $conf["dismissed"][] = $params["id"];
        $this->saveConf($conf);
        return count($conf["dismissed"]);
    }

    /** Show every hidden issue again. */
    public function restoreIssues($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $conf = $this->loadConf();
        $conf["dismissed"] = [];
        $this->saveConf($conf);
        return 0;
    }

    /** "Reviewed up to" time per Eventos tile (security, containers, system); 0 = never. */
    private function eventAcks(): array
    {
        $ack = $this->loadConf()["evack"];
        $out = [];
        foreach (["security", "containers", "system"] as $k) $out[$k] = intval($ack[$k]["ts"] ?? 0);
        return $out;
    }

    /**
     * Mark a tile's events as reviewed up to upTo (the newest event the page showed; never in
     * the future), or with upTo 0 go back to the previous mark. Returns the marks.
     */
    public function ackEvents($params, $context)
    {
        $this->validateMethodContext($context, ["role" => OMV_ROLE_ADMINISTRATOR]);
        $this->validateMethodParams($params, "rpc.omve.ackevents");
        $conf = $this->loadConf();
        $k = $params["kind"];
        $cur = $conf["evack"][$k] ?? ["ts" => 0, "prev" => 0];
        $upTo = min(intval($params["upTo"]), time());
        if ($upTo > 0) $conf["evack"][$k] = ["ts" => max($upTo, intval($cur["ts"] ?? 0)), "prev" => intval($cur["ts"] ?? 0)];
        else $conf["evack"][$k] = ["ts" => intval($cur["prev"] ?? 0), "prev" => 0];
        $this->saveConf($conf);
        return $this->eventAcks();
    }
}
