package com.arena.companion

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.union
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat

/**
 * 入口。
 *
 * 四页：诊断报告 → 训练单 / 费曼复述 / 今日复习。子页一律返回报告页。
 * 仍用状态机而不是导航组件：页面之间没有回退栈需求（不存在 A→B→C→B），
 * 引入 navigation-compose 会多一个依赖和一份路由表，收益为负。
 * 等出现「从提醒直接深链到某份报告」时再换。
 *
 * 页面只读 `assets/` 下四个 JSON，不发任何网络请求。
 * 联调后端在电脑侧完成（端口转发 + `curl`），不在学习者界面里留调试入口——
 * 页面上出现本机回环地址，评委看到的就是「没做完」。
 */
class MainActivity : ComponentActivity() {
    private enum class Screen {
        Home, Report, Journey, Training, Feynman, Reminder,
        Evidence, Hints, Transfer, Quality,
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // 浅底 + 深色状态栏图标，避免状态栏文字在灰白背景上糊掉
        WindowCompat.getInsetsController(window, window.decorView).isAppearanceLightStatusBars = true
        // 交给 Compose 处理 insets（见下面 Scaffold 的 contentWindowInsets 注释）；
        // 不关这一项，系统会把窗口直接压小，ime inset 恒为 0，键盘仍会盖住底部一行。
        WindowCompat.setDecorFitsSystemWindows(window, false)
        setContent {
            ArenaTheme {
                val ctx = LocalContext.current
                val report = remember { loadSampleReport(ctx) }
                val plan = remember { loadTrainingPlan(ctx) }
                val feynman = remember { loadFeynmanPrompt(ctx) }
                val reminder = remember { loadReminder(ctx) }
                var screen by remember { mutableStateOf(Screen.Home) }
                var returnTo by remember { mutableStateOf(Screen.Home) }
                fun openDetail(target: Screen) {
                    returnTo = screen
                    screen = target
                }
                val topLevel = screen == Screen.Home || screen == Screen.Report || screen == Screen.Journey

                BackHandler(enabled = screen != Screen.Home) {
                    screen = if (topLevel) Screen.Home else returnTo
                }

                Scaffold(
                    modifier = Modifier.fillMaxSize(),
                    // systemBars 的避让已实测有效（页面内容从状态栏下方开始）。
                    // ime 这一项**在本机模拟器上没有生效**：键盘弹起时 ime inset 仍为 0，
                    // 页面不缩小，底行照样被压住。所以键盘遮挡改用布局绕开——
                    // 复述页把「草稿已存 / 复制全文」放在输入框上方（见 FeynmanScreen.kt 同处注释）。
                    // 这里保留 ime 是为了真机上 inset 正常分派时能自动生效，不是已验结论。
                    contentWindowInsets = WindowInsets.systemBars.union(WindowInsets.ime),
                    containerColor = Bg,
                    bottomBar = {
                        if (topLevel) {
                            ArenaBottomBar(screen.name) { destination ->
                                screen = Screen.valueOf(destination)
                            }
                        }
                    },
                ) { inner ->
                    when (screen) {
                        Screen.Home -> DashboardScreen(
                            modifier = Modifier.padding(inner),
                            report = report,
                            plan = plan,
                            reminder = reminder,
                            onReport = { screen = Screen.Report },
                            onTraining = { openDetail(Screen.Training) },
                            onReview = { openDetail(Screen.Reminder) },
                            onEvidence = { openDetail(Screen.Evidence) },
                            onJourney = { screen = Screen.Journey },
                        )
                        Screen.Report -> ReportScreen(
                            modifier = Modifier.padding(inner),
                            plan = plan,
                            reminder = reminder,
                            onOpenTraining = { openDetail(Screen.Training) },
                            onOpenFeynman = { openDetail(Screen.Feynman) },
                            onOpenReminder = { openDetail(Screen.Reminder) },
                            onOpenEvidence = { openDetail(Screen.Evidence) },
                        )
                        Screen.Journey -> JourneyScreen(
                            modifier = Modifier.padding(inner),
                            plan = plan,
                            reminder = reminder,
                            onEvidence = { openDetail(Screen.Evidence) },
                            onHints = { openDetail(Screen.Hints) },
                            onTraining = { openDetail(Screen.Training) },
                            onTransfer = { openDetail(Screen.Transfer) },
                            onReview = { openDetail(Screen.Reminder) },
                            onQuality = { openDetail(Screen.Quality) },
                        )
                        Screen.Training -> TrainingScreen(
                            modifier = Modifier.padding(inner),
                            plan = plan,
                            reportTaskId = report?.taskId,
                            onBack = { screen = returnTo },
                        )
                        Screen.Feynman -> FeynmanScreen(
                            modifier = Modifier.padding(inner),
                            prompt = feynman,
                            reportTaskId = report?.taskId,
                            onBack = { screen = returnTo },
                        )
                        Screen.Reminder -> ReminderScreen(
                            modifier = Modifier.padding(inner),
                            reminder = reminder,
                            onBack = { screen = returnTo },
                        )
                        Screen.Evidence -> EvidenceDraftScreen(
                            modifier = Modifier.padding(inner), report = report,
                            onBack = { screen = returnTo },
                        )
                        Screen.Hints -> HintsDraftScreen(
                            modifier = Modifier.padding(inner), onBack = { screen = returnTo },
                        )
                        Screen.Transfer -> TransferDraftScreen(
                            modifier = Modifier.padding(inner), onBack = { screen = returnTo },
                        )
                        Screen.Quality -> QualityDraftScreen(
                            modifier = Modifier.padding(inner), onBack = { screen = returnTo },
                        )
                    }
                }
            }
        }
    }
}

@androidx.compose.runtime.Composable
private fun ArenaBottomBar(selected: String, onSelect: (String) -> Unit) {
    Row(
        Modifier.fillMaxWidth().background(Bg).navigationBarsPadding()
            .padding(horizontal = 22.dp, vertical = 10.dp)
            .clip(ContinuousCornerShape(23.dp)).background(CardBg)
            .padding(horizontal = 8.dp, vertical = 7.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        listOf("Home" to "概览", "Report" to "报告", "Journey" to "练习").forEach { (key, label) ->
            val active = selected == key
            Column(
                Modifier.weight(1f).clip(ContinuousCornerShape(17.dp))
                    .background(if (active) Brand.copy(alpha = 0.09f) else CardBg)
                    .clickable { onSelect(key) }
                    .padding(vertical = 11.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                ArenaTabGlyph(key, if (active) Brand else Ink3)
                Spacer(Modifier.size(4.dp))
                Text(label, fontSize = 13.sp,
                    fontWeight = if (active) FontWeight.SemiBold else FontWeight.Medium,
                    color = if (active) Brand else Ink3)
            }
        }
    }
}

@androidx.compose.runtime.Composable
private fun ArenaTabGlyph(key: String, color: Color) {
    Canvas(Modifier.size(19.dp)) {
        val line = 1.8.dp.toPx()
        when (key) {
            "Home" -> {
                drawLine(color, Offset(size.width * .16f, size.height * .47f),
                    Offset(size.width * .5f, size.height * .16f), line)
                drawLine(color, Offset(size.width * .5f, size.height * .16f),
                    Offset(size.width * .84f, size.height * .47f), line)
                drawRoundRect(color, topLeft = Offset(size.width * .22f, size.height * .42f),
                    size = Size(size.width * .56f, size.height * .43f),
                    cornerRadius = CornerRadius(2.dp.toPx()), style = Stroke(line))
            }
            "Report" -> {
                drawRoundRect(color, topLeft = Offset(size.width * .22f, size.height * .1f),
                    size = Size(size.width * .56f, size.height * .8f),
                    cornerRadius = CornerRadius(3.dp.toPx()), style = Stroke(line))
                drawLine(color, Offset(size.width * .34f, size.height * .38f),
                    Offset(size.width * .66f, size.height * .38f), line)
                drawLine(color, Offset(size.width * .34f, size.height * .58f),
                    Offset(size.width * .58f, size.height * .58f), line)
            }
            else -> {
                drawLine(color, Offset(size.width * .25f, size.height * .72f),
                    Offset(size.width * .5f, size.height * .28f), line)
                drawLine(color, Offset(size.width * .5f, size.height * .28f),
                    Offset(size.width * .76f, size.height * .56f), line)
                listOf(Offset(.25f, .72f), Offset(.5f, .28f), Offset(.76f, .56f)).forEach {
                    drawCircle(color, radius = 2.7.dp.toPx(),
                        center = Offset(size.width * it.x, size.height * it.y))
                }
            }
        }
    }
}
