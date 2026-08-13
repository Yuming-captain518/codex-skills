/**
 * HTML 转长图截图脚本
 * 使用 Playwright + 系统 Edge/Chrome 浏览器截取完整页面长图
 *
 * 用法:
 *   node screenshot.js                          # 默认截图 daily_brief.html → daily_brief.png
 *   node screenshot.js input.html output.png    # 指定输入输出
 *
 * 环境变量:
 *   SCREENSHOT_WIDTH    截图宽度（默认 800）
 *   SCREENSHOT_SCALE    缩放倍数（默认 2）
 *   BROWSER_CHANNEL     浏览器通道（默认 msedge，可选 chrome）
 */
const { chromium } = require('playwright');
const path = require('path');
const fs = require('fs');

(async () => {
  const inputPath = path.resolve(process.argv[2] || 'daily_brief.html');
  const outputPath = path.resolve(process.argv[3] || 'daily_brief.png');
  const width = parseInt(process.env.SCREENSHOT_WIDTH || '800', 10);
  const scale = parseInt(process.env.SCREENSHOT_SCALE || '2', 10);
  const channel = process.env.BROWSER_CHANNEL || 'msedge';

  if (!fs.existsSync(inputPath)) {
    console.error('错误: HTML 文件不存在:', inputPath);
    process.exit(1);
  }

  console.log('输入:', inputPath);
  console.log('输出:', outputPath);
  console.log('宽度:', width, '缩放:', scale, '浏览器:', channel);

  let browser;
  try {
    browser = await chromium.launch({ channel, headless: true });
  } catch (e) {
    // 如果指定浏览器不可用，尝试 chromium 默认
    console.log(channel + ' 不可用，尝试默认 chromium...');
    browser = await chromium.launch({ headless: true });
  }

  const page = await browser.newPage({
    viewport: { width, height: 1200 },
    deviceScaleFactor: scale,
  });

  const fileUrl = 'file:///' + inputPath.replace(/\\/g, '/');
  await page.goto(fileUrl, { waitUntil: 'networkidle' });
  await page.waitForTimeout(1000); // 等待字体和布局稳定

  await page.screenshot({
    path: outputPath,
    fullPage: true,
    type: 'png',
  });

  const stats = fs.statSync(outputPath);
  console.log('截图完成:', outputPath, '(' + (stats.size / 1024 / 1024).toFixed(2) + 'MB)');
  await browser.close();
})();
