<#
一键部署脚本：提交 -> 打包 -> 上传 -> 解压 -> 重启 -> 验证

用法（在项目根目录或任意位置执行都行）：
  .\deploy\deploy.ps1                       # 自动提交并部署
  .\deploy\deploy.ps1 -Message "改了行情"    # 指定本次提交说明
  .\deploy\deploy.ps1 -DryRun                # 只做本地检查和打包，不上传
  .\deploy\deploy.ps1 -NoCommit              # 不提交，直接部署当前 master
  .\deploy\deploy.ps1 -Key "D:\keys\a.pem" -Server "root@1.2.3.4" -AppDir "/opt/app"

说明：
- 服务器上的 data/ 目录不在代码包里，不会覆盖持仓、白名单和扫描结果。
- tar 只覆盖同名文件，不删除服务器上多余的文件；删过文件时请手动清理或改用 rsync。
- 用 root 解压后必须 chown 给 quant，否则服务读不到数据文件（脚本已包含）。
#>
[CmdletBinding()]
param(
    [string]$Message = "",
    [string]$Server = "root@59.110.71.167",
    [string]$Key = "C:\Users\13184\Downloads\吴磊阿里云.pem",
    [string]$AppDir = "/opt/quant-engine",
    [switch]$NoCommit,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    OK  $text" -ForegroundColor Green }
function Warn($text) { Write-Host "    注意 $text" -ForegroundColor Yellow }
function Fail($text) {
    Write-Host "`n失败：$text" -ForegroundColor Red
    exit 1
}

# 1. 定位项目根目录（脚本在 deploy/ 下，上一级就是仓库根）
$root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path (Join-Path $root ".git"))) {
    Fail "没在 $root 找到 .git，请把脚本放在项目的 deploy 目录里运行"
}
Set-Location $root
Ok "项目目录 $root"

# 2. 检查依赖命令
foreach ($cmd in @("git", "ssh", "scp")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Fail "找不到 $cmd 命令。git 请装 Git for Windows；ssh/scp 请在「设置-应用-可选功能」里装 OpenSSH 客户端"
    }
}
Ok "git / ssh / scp 均可用"

# 3. 当前分支必须是 master（服务器按 master 解压）
$branch = (git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne "master") {
    Fail "当前分支是 $branch，请先切回 master：git checkout master"
}

# 4. 有未提交改动就先提交
$dirty = git status --porcelain
if ($dirty) {
    if ($NoCommit) {
        Warn "有未提交改动，但指定了 -NoCommit，将按已提交的 master 部署"
    } else {
        Step "提交本地改动"
        if (-not $Message) { $Message = "deploy: 自动部署 " + (Get-Date -Format "yyyy-MM-dd HH:mm") }
        git add -A
        git commit -m $Message | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "git commit 失败" }
        Ok "已提交：$Message"
    }
} else {
    Ok "工作区干净，无需提交"
}

$head = (git log -1 --format="%h %s").Trim()
Ok "本次部署版本 $head"

# 5. 密钥与连通性前置检查
if (-not (Test-Path $Key)) {
    Fail "找不到密钥文件：$Key`n用 -Key 指定正确路径，例如 -Key `"D:\keys\wu.pem`""
}
Ok "密钥文件存在"

# 6. 打包（只打已提交内容，不含 data/、__pycache__）
Step "打包当前代码"
$tar = Join-Path $env:TEMP "qe.tar.gz"
if (Test-Path $tar) { Remove-Item $tar -Force }
git archive --format=tar.gz -o $tar master
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $tar)) { Fail "git archive 打包失败" }
$sizeKb = [math]::Round((Get-Item $tar).Length / 1KB, 1)
Ok "已生成 $tar（$sizeKb KB）"

if ($DryRun) {
    Write-Host "`n-DryRun：只到打包这一步，没有上传和重启。" -ForegroundColor Yellow
    exit 0
}

# 7. 上传
Step "上传到 $Server"
scp -i $Key -o StrictHostKeyChecking=no $tar "${Server}:/tmp/qe.tar.gz"
if ($LASTEXITCODE -ne 0) { Fail "scp 上传失败，请检查服务器 IP、密钥权限和网络" }
Ok "上传完成"

# 8. 解压、修正属主、重启、验证
Step "服务器解压并重启服务"
$remote = "cd $AppDir && tar xzf /tmp/qe.tar.gz && rm -f /tmp/qe.tar.gz && " +
          "chown -R quant:quant $AppDir && systemctl restart quant-engine && sleep 2 && " +
          "systemctl is-active quant-engine && curl -s --max-time 5 http://127.0.0.1:3000/api/health"
$result = ssh -i $Key -o StrictHostKeyChecking=no $Server $remote
if ($LASTEXITCODE -ne 0) {
    Fail "远程执行失败，看日志：ssh -i `"$Key`" $Server `"journalctl -u quant-engine -n 50 --no-pager`""
}
$result | Out-Host
$text = ($result -join "`n")
if ($text -notmatch "active") { Fail "服务没有变成 active，请查看上面的输出" }

# 9. 收尾
Remove-Item $tar -Force -ErrorAction SilentlyContinue
Write-Host "`n部署成功" -ForegroundColor Green
Write-Host "  版本：$head"
Write-Host "  地址：http://$($Server.Split('@')[-1]):3000/app"
Write-Host "  提示：浏览器按 Ctrl + F5 强刷，避免用到旧页面缓存"
