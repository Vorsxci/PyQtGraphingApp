"""Display language: English (built in), Japanese and Chinese (Simplified).

The UI is written in English. Instead of wrapping every string in the code,
:class:`Translator` watches widgets as they appear and swaps known English
texts (menus, buttons, labels, tabs, group titles, window titles) for the
chosen language. It remembers each widget's English text, so the language can
be switched while the app is running, and back.

Only exact matches from :data:`TABLE` are translated, so data (column names,
graph names, numbers) is never touched. Drop-down choices and long tooltips
stay in English for now.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDockWidget,
    QGroupBox,
    QLabel,
    QMenu,
    QMenuBar,
    QTabBar,
    QToolBar,
    QWidget,
)

LANGUAGES = {"en": "English", "ja": "日本語 (Japanese)", "zh": "中文 (简体, Chinese)"}
DEFAULT = "en"

# (English, Japanese, Chinese Simplified). Wording follows Office/Excel where it exists.
_ROWS: list[tuple[str, str, str]] = [
    # menus
    ("&File", "ファイル(&F)", "文件(&F)"),
    ("&Edit", "編集(&E)", "编辑(&E)"),
    ("&View", "表示(&V)", "视图(&V)"),
    ("&Chart", "グラフ(&C)", "图表(&C)"),
    ("&Settings", "設定(&S)", "设置(&S)"),
    ("Open &Recent", "最近使ったファイル(&R)", "最近打开(&R)"),
    ("New Project", "新しいプロジェクト", "新建项目"),
    ("Open Project…", "プロジェクトを開く…", "打开项目…"),
    ("Save Project", "プロジェクトを保存", "保存项目"),
    ("Save Project As…", "名前を付けてプロジェクトを保存…", "项目另存为…"),
    ("Open CSV…", "CSV を開く…", "打开 CSV…"),
    ("Import CSV with Options…", "オプションを指定して CSV をインポート…", "按选项导入 CSV…"),
    ("Reload", "再読み込み", "重新加载"),
    ("Export…", "エクスポート…", "导出…"),
    ("Quit", "終了", "退出"),
    ("Undo", "元に戻す", "撤销"),
    ("Redo", "やり直し", "重做"),
    ("Copy Graph as Picture", "グラフを図としてコピー", "将图表复制为图片"),
    ("Click Chart to Format", "クリックで書式設定", "单击图表设置格式"),
    ("Format Pane", "書式設定ウィンドウ", "格式窗格"),
    ("New Graph", "新しいグラフ", "新建图表"),
    ("Duplicate Graph", "グラフを複製", "复制图表"),
    ("Change Chart Type…", "グラフの種類の変更…", "更改图表类型…"),
    ("Change Chart Type", "グラフの種類の変更", "更改图表类型"),
    ("Add Chart Element", "グラフ要素を追加", "添加图表元素"),
    ("Combine Repeated X Values", "同じ X の値をまとめる", "合并重复的 X 值"),
    ("Sort by X", "X で並べ替え", "按 X 排序"),
    ("Stop Tool", "ツールを終了", "停止工具"),
    ("Rename…", "名前の変更…", "重命名…"),
    ("Duplicate", "複製", "复制"),
    ("Close", "閉じる", "关闭"),
    # chart elements
    ("Axes", "軸", "坐标轴"),
    ("Axis Titles", "軸ラベル", "坐标轴标题"),
    ("Chart Title", "グラフ タイトル", "图表标题"),
    ("Data Labels", "データ ラベル", "数据标签"),
    ("Error Bars", "誤差範囲", "误差线"),
    ("Gridlines", "目盛線", "网格线"),
    ("Legend", "凡例", "图例"),
    ("Trendline", "近似曲線", "趋势线"),
    ("None", "なし", "无"),
    ("Primary Horizontal", "第 1 横軸", "主要横坐标轴"),
    ("Primary Vertical", "第 1 縦軸", "主要纵坐标轴"),
    ("Primary Major Horizontal", "第 1 主横軸", "主轴主要水平网格线"),
    ("Primary Major Vertical", "第 1 主縦軸", "主轴主要垂直网格线"),
    ("Primary Minor Horizontal", "第 1 補助横軸", "主轴次要水平网格线"),
    ("Primary Minor Vertical", "第 1 補助縦軸", "主轴次要垂直网格线"),
    ("Above Chart", "グラフの上", "图表上方"),
    ("Right", "右", "右"),
    ("Left", "左", "左"),
    ("Top", "上", "顶部"),
    ("Bottom", "下", "底部"),
    ("Standard Error", "標準誤差", "标准误差"),
    ("Standard Deviation", "標準偏差", "标准偏差"),
    ("Percentage", "パーセンテージ", "百分比"),
    ("Linear", "線形", "线性"),
    ("Exponential", "指数", "指数"),
    ("Logarithmic", "対数", "对数"),
    ("Polynomial", "多項式", "多项式"),
    ("Power", "累乗", "幂"),
    ("Moving Average", "移動平均", "移动平均"),
    ("More Title Options…", "その他のタイトル オプション…", "其他标题选项…"),
    ("More Data Label Options…", "その他のデータ ラベル オプション…", "其他数据标签选项…"),
    ("More Error Bar Options…", "その他の誤差範囲オプション…", "其他误差线选项…"),
    ("More Trendline Options…", "その他の近似曲線オプション…", "其他趋势线选项…"),
    ("Horizontal Axis", "横軸", "横坐标轴"),
    ("Vertical Axis", "縦軸", "纵坐标轴"),
    ("Horizontal Axis Title", "横軸ラベル", "横坐标轴标题"),
    ("Vertical Axis Title", "縦軸ラベル", "纵坐标轴标题"),
    # sheets and side panel
    ("Data", "データ", "数据"),
    ("Graph", "グラフ", "图表"),
    ("Figure", "図", "组图"),
    ("Dataset", "データセット", "数据集"),
    ("X values", "X の値", "X 值"),
    ("Series (Y)", "系列 (Y)", "系列 (Y)"),
    ("Group by", "グループ化", "分组依据"),
    ("Add Series from Another File", "別のファイルから系列を追加", "从其他文件添加系列"),
    ("Open another file first (File › Open)", "先に別のファイルを開いてください (ファイル › 開く)",
     "请先打开另一个文件 (文件 › 打开)"),
    ("Ctrl/Shift-click to pick several series.", "Ctrl/Shift キーを押しながらクリックで複数選択。",
     "按住 Ctrl/Shift 单击可选择多个系列。"),
    ("Tools", "ツール", "工具"),
    ("Live update", "自動更新", "实时更新"),
    ("Render", "描画", "绘制"),
    ("No dataset loaded", "データセットが読み込まれていません", "未加载数据集"),
    ("Clear", "クリア", "清除"),
    ("Pen", "ペン", "笔"),
    ("Highlighter", "蛍光ペン", "荧光笔"),
    # format pane
    ("Format", "書式設定", "设置格式"),
    ("Format Chart Area", "グラフ エリアの書式設定", "设置图表区格式"),
    ("Format Plot Area", "プロット エリアの書式設定", "设置绘图区格式"),
    ("Format Chart Title", "グラフ タイトルの書式設定", "设置图表标题格式"),
    ("Format Axis", "軸の書式設定", "设置坐标轴格式"),
    ("Format Legend", "凡例の書式設定", "设置图例格式"),
    ("Format Data Series", "データ系列の書式設定", "设置数据系列格式"),
    ("Format Annotation", "注釈の書式設定", "设置注释格式"),
    ("Open a CSV file to format its chart.", "CSV ファイルを開くとグラフの書式を設定できます。",
     "打开 CSV 文件后即可设置图表格式。"),
    ("Line", "線", "线条"),
    ("Marker", "マーカー", "标记"),
    ("Color", "色", "颜色"),
    ("Transparency", "透明度", "透明度"),
    ("Width", "幅", "宽度"),
    ("Height", "高さ", "高度"),
    ("Dash type", "実線/点線", "短划线类型"),
    ("Cap type", "線の先端", "线端类型"),
    ("Join type", "線の結合点", "联接类型"),
    ("Smoothed line", "スムージング", "平滑线"),
    ("Solid line", "線 (単色)", "实线"),
    ("No line", "線なし", "无线条"),
    ("Fill", "塗りつぶし", "填充"),
    ("Fill color", "塗りつぶしの色", "填充颜色"),
    ("Border", "枠線", "边框"),
    ("Font", "フォント", "字体"),
    ("Font size", "フォント サイズ", "字号"),
    ("Text", "テキスト", "文本"),
    ("Show chart title", "グラフ タイトルを表示", "显示图表标题"),
    ("Show axis", "軸を表示", "显示坐标轴"),
    ("Show axis title", "軸ラベルを表示", "显示坐标轴标题"),
    ("Axis Options", "軸のオプション", "坐标轴选项"),
    ("Axis Title", "軸ラベル", "坐标轴标题"),
    ("Title Options", "タイトルのオプション", "标题选项"),
    ("Legend Options", "凡例のオプション", "图例选项"),
    ("Series Options", "系列のオプション", "系列选项"),
    ("Series Colors", "系列の色", "系列颜色"),
    ("Minimum", "最小値", "最小值"),
    ("Maximum", "最大値", "最大值"),
    ("Major unit", "主目盛間隔", "主要单位"),
    ("Logarithmic scale", "対数目盛", "对数刻度"),
    ("Values in reverse order", "軸を反転する", "逆序刻度值"),
    ("Number format", "表示形式", "数字格式"),
    ("Tick label size", "目盛ラベルのサイズ", "刻度标签大小"),
    ("Position", "位置", "位置"),
    ("Labels", "ラベル", "标签"),
    ("Visible", "表示", "可见"),
    ("Type", "種類", "类型"),
    ("Direction", "方向", "方向"),
    ("End caps", "終点スタイル", "末端样式"),
    ("Polynomial order", "次数", "顺序"),
    ("Moving average period", "区間", "周期"),
    ("Display equation on chart", "グラフに数式を表示する", "显示公式"),
    ("Display R-squared on chart", "グラフに R-2 乗値を表示する", "显示 R 平方值"),
    ("Palette", "パレット", "调色板"),
    ("Heatmap", "ヒートマップ", "热图"),
    ("Contour Map", "等高線図", "等高线图"),
    ("Color scale", "カラースケール", "色标"),
    ("Color Scale", "カラースケール", "色标"),
    ("Show Color Scale", "カラースケールを表示", "显示色标"),
    ("Show color scale", "カラースケールを表示", "显示色标"),
    ("Scale title", "スケールのタイトル", "色标标题"),
    ("Name", "名前", "名称"),
    ("Alignment", "配置", "对齐方式"),
    ("Delete", "削除", "删除"),
    ("Automatic", "自動", "自动"),
    ("Auto", "自動", "自动"),
    ("No Fill", "塗りつぶしなし", "无填充"),
    ("More Colors…", "その他の色…", "其他颜色…"),
    ("No Fill (transparent)", "塗りつぶしなし (透明)", "无填充 (透明)"),
    ("Major horizontal", "主横軸", "主要水平"),
    ("Major vertical", "主縦軸", "主要垂直"),
    ("Minor horizontal", "補助横軸", "次要水平"),
    ("Minor vertical", "補助縦軸", "次要垂直"),
    ("Bar width", "棒の幅", "条形宽度"),
    ("Default line width", "既定の線の幅", "默认线宽"),
    ("Default marker size", "既定のマーカー サイズ", "默认标记大小"),
    ("Chart Size", "グラフのサイズ", "图表尺寸"),
    ("Box around text", "テキストを枠で囲む", "文本加边框"),
    ("Custom error column", "ユーザー設定の誤差列", "自定义误差列"),
    # data sheet
    ("New Table", "新しい表", "新建表格"),
    ("Add Function…", "関数の追加…", "添加函数…"),
    ("Add Function of This Column…", "この列の関数を追加…", "为此列添加函数…"),
    ("Edit Function…", "関数の編集…", "编辑函数…"),
    ("Convert to Values", "値に変換", "转换为数值"),
    ("Copy", "コピー", "复制"),
    ("Paste", "貼り付け", "粘贴"),
    ("Clear Contents", "数式と値のクリア", "清除内容"),
    ("Insert Row Above", "上に行を挿入", "在上方插入行"),
    ("Insert Row Below", "下に行を挿入", "在下方插入行"),
    ("Insert Column Left…", "左に列を挿入…", "在左侧插入列…"),
    ("Insert Column Right…", "右に列を挿入…", "在右侧插入列…"),
    ("Delete Row(s)", "行の削除", "删除行"),
    ("Delete Column(s)", "列の削除", "删除列"),
    ("Function", "関数", "函数"),
    ("Of cells", "対象のセル", "单元格范围"),
    ("Result", "結果", "结果"),
    ("One value", "1 つの値", "单个值"),
    ("One per row (fills down the column)", "行ごと (列に入力)", "每行一个 (向下填充)"),
    ("New column name", "新しい列の名前", "新列名称"),
    ("Open a CSV (Ctrl+O), or press New Table to type or paste data",
     "CSV を開く (Ctrl+O) か、[新しい表] を押してデータを入力・貼り付けします",
     "打开 CSV (Ctrl+O)，或点击“新建表格”输入或粘贴数据"),
    # import
    ("Import", "インポート", "导入"),
    ("Table:", "表:", "表格:"),
    ("Header on line", "見出しの行", "标题所在行"),
    ("Data starts on line", "データの開始行", "数据起始行"),
    ("Custom (set the lines below)", "ユーザー設定 (下で行を指定)", "自定义 (在下方设置行)"),
    ("Tip: click a line in the file to use it as the header row.",
     "ヒント: ファイル内の行をクリックすると見出し行になります。",
     "提示：单击文件中的某一行可将其设为标题行。"),
    ("<b>File</b> (header line in orange, data lines in green)",
     "<b>ファイル</b> (見出し行はオレンジ、データ行は緑)",
     "<b>文件</b> (标题行为橙色，数据行为绿色)"),
    # export
    ("File type", "ファイルの種類", "文件类型"),
    ("Resolution", "解像度", "分辨率"),
    ("JPG quality", "JPG の品質", "JPG 质量"),
    # figure sheet
    ("Insert Graph", "グラフの挿入", "插入图表"),
    ("Image…", "画像…", "图片…"),
    ("Shapes", "図形", "形状"),
    ("Rectangle", "四角形", "矩形"),
    ("Rounded Rectangle", "角丸四角形", "圆角矩形"),
    ("Ellipse", "楕円", "椭圆"),
    ("Arrange", "整列", "排列"),
    ("Align Left", "左揃え", "左对齐"),
    ("Align Center", "左右中央揃え", "水平居中"),
    ("Align Right", "右揃え", "右对齐"),
    ("Align Top", "上揃え", "顶端对齐"),
    ("Align Middle", "上下中央揃え", "垂直居中"),
    ("Align Bottom", "下揃え", "底端对齐"),
    ("Align to Page", "ページに合わせて配置", "对齐页面"),
    ("Distribute Horizontally", "左右に整列", "横向分布"),
    ("Distribute Vertically", "上下に整列", "纵向分布"),
    ("Same Size", "同じサイズ", "相同大小"),
    ("Layout Template", "レイアウト テンプレート", "版式模板"),
    ("Panel Labels", "パネル ラベル", "面板标签"),
    ("Remove Panel Labels", "パネル ラベルを削除", "删除面板标签"),
    ("Bring to Front", "最前面へ移動", "置于顶层"),
    ("Send to Back", "最背面へ移動", "置于底层"),
    ("Fit", "全体表示", "适应"),
    ("Export Figure…", "図をエクスポート…", "导出组图…"),
    ("Fit Page to Content", "ページを内容に合わせる", "页面适应内容"),
    ("Scale content with the page", "ページに合わせて内容を拡大縮小", "内容随页面缩放"),
    ("Edit This Graph", "このグラフを編集", "编辑此图表"),
    ("Edit Text", "テキストの編集", "编辑文本"),
    ("Preset", "プリセット", "预设"),
    ("Size", "サイズ", "大小"),
    ("Background", "背景", "背景"),
    ("Lock aspect ratio", "縦横比を固定", "锁定纵横比"),
    ("Bold", "太字", "加粗"),
    ("Colour", "色", "颜色"),
    ("Line colour", "線の色", "线条颜色"),
    ("Line width", "線の幅", "线宽"),
    ("Arrow head", "矢印の先端", "箭头"),
    ("Custom", "ユーザー設定", "自定义"),
    ("<b>Page</b>", "<b>ページ</b>", "<b>页面</b>"),
    ("<b>Export</b>", "<b>エクスポート</b>", "<b>导出</b>"),
    ("<b>Position and size</b>", "<b>位置とサイズ</b>", "<b>位置和大小</b>"),
    # right-click menus and sheet toolbars
    ("Cut", "切り取り", "剪切"),
    ("Select All", "すべて選択", "全选"),
    ("Flip Horizontal", "左右反転", "水平翻转"),
    ("Flip Vertical", "上下反転", "垂直翻转"),
    ("Align", "配置", "对齐"),
    ("Bring Forward", "前面へ移動", "上移一层"),
    ("Send Backward", "背面へ移動", "下移一层"),
    ("Paste Series", "系列の貼り付け", "粘贴系列"),
    ("Reset Zoom", "ズームをリセット", "重置缩放"),
    ("Fit to Figure", "図に合わせる", "适应图形"),
    ("Delete Table", "テーブルを削除", "删除表格"),
    ("Theme Colors", "テーマの色", "主题颜色"),
    ("Font Size", "フォント サイズ", "字号"),
    ("Invert Colors (High Contrast)", "色を反転 (ハイコントラスト)", "反转颜色（高对比度）"),
    ("Black background with white text, axes and gridlines, for presentations that ask for dark, high-contrast graphs. Click again for white.",
     "黒い背景に白い文字・軸・目盛線。暗い高コントラストのグラフが必要な発表用です。もう一度クリックすると白に戻ります。",
     "黑色背景配白色文字、坐标轴和网格线，适用于要求深色高对比度图表的演示。再次单击恢复白色。"),
    ("Axis line color", "軸の線の色", "坐标轴线条颜色"),
    ("Axis line width", "軸の線の幅", "坐标轴线条宽度"),
    ("Labels Match Line Color", "ラベルを線の色に合わせる", "标签与线条颜色一致"),
    ("Give the tick labels the axis line's colour (e.g. all white on a dark chart)",
     "目盛ラベルを軸の線と同じ色にします (暗い背景で白にする場合など)",
     "使刻度标签与坐标轴线条颜色相同（例如深色图表上全部为白色）"),
    ("Increase Font Size", "フォント サイズの拡大", "增大字号"),
    ("Decrease Font Size", "フォント サイズの縮小", "减小字号"),
    ("Increase Font Size (Ctrl+Shift+>)", "フォント サイズの拡大 (Ctrl+Shift+>)", "增大字号 (Ctrl+Shift+>)"),
    ("Decrease Font Size (Ctrl+Shift+<)", "フォント サイズの縮小 (Ctrl+Shift+<)", "减小字号 (Ctrl+Shift+<)"),
    ("Bold (Ctrl+B)", "太字 (Ctrl+B)", "加粗 (Ctrl+B)"),
    ("Italic (Ctrl+I)", "斜体 (Ctrl+I)", "倾斜 (Ctrl+I)"),
    ("Font Color", "フォントの色", "字体颜色"),
    ("Center", "中央揃え", "居中"),
    ("Standard Colors", "標準の色", "标准色"),
    ("Chart Colors", "グラフの色", "图表颜色"),
    ("Recent Colors", "最近使用した色", "最近使用的颜色"),
    ("Colors", "色", "颜色"),
    ("Format Axis Title", "軸ラベルの書式設定", "设置坐标轴标题格式"),
    ("Italic", "斜体", "倾斜"),
    ("Tick label font", "目盛ラベルのフォント", "刻度标签字体"),
    ("Tick label color", "目盛ラベルの色", "刻度标签颜色"),
    ("Same as chart", "グラフと同じ", "与图表相同"),
    ("Z values", "Z の値", "Z 值"),
    ("Polar", "極座標", "极坐标"),
    ("Ternary", "三角図", "三元图"),
    ("Energy Diagram", "エネルギー図", "能级图"),
    ("Method Comparison", "測定法の比較", "方法比较"),
    ("Distribution", "分布", "分布"),
    ("Bins", "ビンの数", "箱数"),
    ("Show data points", "データ点を表示", "显示数据点"),
    ("Mark the mean", "平均を表示", "标记平均值"),
    ("Each series is one group; with Group by,\nthe first series is split per group.",
     "系列ごとに 1 グループです。グループ化を使うと、\n最初の系列がグループごとに分かれます。",
     "每个系列为一组；使用分组时，\n第一个系列按组拆分。"),
    ("Statistical", "統計", "统计"),
    ("Plot series on", "系列のプロット先", "系列绘制在"),
    ("Primary axis", "主軸", "主坐标轴"),
    ("Secondary axis", "第 2 軸", "次坐标轴"),
    ("Secondary Vertical (Y2) Axis", "第 2 縦 (Y2) 軸", "次要纵 (Y2) 坐标轴"),
    ("Secondary Vertical Axis Title", "第 2 縦軸ラベル", "次要纵坐标轴标题"),
    ("Secondary Vertical Axis", "第 2 縦軸", "次要纵坐标轴"),
    ("Vertical offset", "縦方向のずらし幅", "垂直偏移"),
    ("Horizontal shift", "横方向のずらし幅", "水平偏移"),
    ("Bubbles", "バブル", "气泡"),
    ("Largest bubble", "最大のバブル", "最大气泡"),
    ("Bubble size", "バブルのサイズ", "气泡大小"),
    ("(last series)", "(最後の系列)", "(最后一个系列)"),
    ("The chart type (Change Chart Type) makes this axis logarithmic.",
     "グラフの種類 (グラフの種類の変更) により、この軸は対数になっています。",
     "图表类型 (更改图表类型) 使此坐标轴为对数刻度。"),
    ("Change data", "データの変更", "更改数据"),
    ("Keep", "残す", "保留"),
    ("This graph has drawings, text boxes or pinned points.",
     "このグラフには描画、テキスト ボックス、またはピン留めした点があります。",
     "此图表包含绘图、文本框或固定的点。"),
    ("They may not match the new data. Keep them or clear them?",
     "新しいデータと合わない可能性があります。残しますか、それともクリアしますか?",
     "它们可能与新数据不匹配。保留还是清除?"),
    ("Type, amount and direction for this series only.\nAdd Chart Element › Error Bars sets every series.",
     "種類・量・方向はこの系列のみに適用されます。\nグラフ要素を追加 › 誤差範囲 で全系列に設定します。",
     "类型、数量和方向仅用于此系列。\n添加图表元素 › 误差线 可设置所有系列。"),
    ("End caps (all series)", "終点キャップ (全系列)", "末端线帽 (所有系列)"),
    ("Both", "両方", "正负偏差"),
    ("Plus", "正方向", "正偏差"),
    ("Minus", "負方向", "负偏差"),
    ("Click the axis title itself for its font, size and colour.",
     "フォント、サイズ、色は軸ラベル自体をクリックして設定します。",
     "单击坐标轴标题本身可设置其字体、大小和颜色。"),
    ("Show as", "表示方法", "显示为"),
    ("Bars", "バー", "误差线"),
    ("Shaded band", "帯 (塗りつぶし)", "阴影带"),
    ("Bars and band", "バーと帯", "误差线和阴影带"),
    ("Show as Bars", "バーで表示", "显示为误差线"),
    ("Show as Shaded band", "帯で表示", "显示为阴影带"),
    ("Show as Bars and band", "バーと帯で表示", "显示为误差线和阴影带"),
    ("Show Errors As", "誤差の表示方法", "误差显示为"),
    ("Error bar color", "誤差範囲の色", "误差线颜色"),
    ("Error bar width", "誤差範囲の線の幅", "误差线宽度"),
    ("Error bar dash type", "誤差範囲の破線の種類", "误差线虚线类型"),
    ("Error bar transparency", "誤差範囲の透明度", "误差线透明度"),
    ("End style", "終点のスタイル", "末端样式"),
    ("End size", "終点のサイズ", "末端大小"),
    ("No cap", "キャップなし", "无线端"),
    ("Cap", "キャップあり", "线端"),
    ("Round", "丸", "圆形"),
    ("Square", "四角", "方形"),
    ("Arrow", "矢印", "箭头"),
    ("Band color", "帯の色", "阴影带颜色"),
    ("Band transparency", "帯の透明度", "阴影带透明度"),
    ("Band smoothing", "帯のスムージング", "阴影带平滑"),
    ("Same as line", "線と同じ", "与线相同"),
    ("Smooth", "スムーズ", "平滑"),
    ("Straight", "直線", "直线"),
    ("Band outline", "帯の枠線", "阴影带轮廓"),
    ("Outline width", "枠線の幅", "轮廓宽度"),
    ("Outline dash type", "枠線の破線の種類", "轮廓虚线类型"),
    ("Scale", "倍率", "缩放"),
    ("Delete the table shown here from the project", "表示中のテーブルをプロジェクトから削除",
     "从项目中删除当前表格"),
    ("Circle", "円", "圆圈"),
    ("Show circle", "円を表示", "显示圆圈"),
    ("Line color", "線の色", "线条颜色"),
    ("Circle Line Width", "円の線の幅", "圆圈线宽"),
    ("Point Circle", "ポイントの円", "数据点圆圈"),
    ("Fit to Figure: resize the plot to fit the chart and pull moved titles and the legend back inside",
     "図に合わせる: プロットをグラフに合わせて調整し、移動したタイトルと凡例を内側に戻します",
     "适应图形：调整绘图区以适应图表，并将移动过的标题和图例拉回图内"),
    ("Clear Drawings and Labels", "描画とラベルをクリア", "清除绘图和标签"),
    ("Add to Figure", "図に追加", "添加到组图"),
    ("Insert Row", "行の挿入", "插入行"),
    ("Insert Column", "列の挿入", "插入列"),
    ("Delete Rows", "行の削除", "删除行"),
    ("Delete Columns", "列の削除", "删除列"),
    ("Connector", "引き出し線", "引导线"),
    ("Reset Position and Size", "位置とサイズのリセット", "重置位置和大小"),
    # settings menu
    ("Display Language", "表示言語", "显示语言"),
    ("Dark Mode", "ダーク モード", "深色模式"),
    ("Light", "ライト", "浅色"),
    ("Dark", "ダーク", "深色"),
    ("Remember Window Layout", "ウィンドウの配置を記憶", "记住窗口布局"),
    ("Default Export Settings…", "既定のエクスポート設定…", "默认导出设置…"),
    ("Open Settings Folder", "設定フォルダーを開く", "打开设置文件夹"),
    ("Reset All Settings…", "すべての設定をリセット…", "重置所有设置…"),
    ("Check for Updates…", "更新プログラムの確認…", "检查更新…"),
    ("Check for Updates at Startup", "起動時に更新を確認", "启动时检查更新"),
    ("Install Now", "今すぐインストール", "立即安装"),
    ("Later", "後で", "稍后"),
    ("Skip This Version", "このバージョンをスキップ", "跳过此版本"),
    ("Open Download Page", "ダウンロード ページを開く", "打开下载页面"),
    ("Update available", "更新プログラムがあります", "有可用更新"),
    ("Copy System Info", "システム情報をコピー", "复制系统信息"),
    ("About PubliGraph Studio", "PubliGraph Studio について", "关于 PubliGraph Studio"),
    ("Version", "バージョン", "版本"),
    ("Created by", "作成者", "作者"),
    ("Operating system", "OS", "操作系统"),
    ("Python", "Python", "Python"),
    ("Libraries", "ライブラリ", "库"),
    ("Settings file", "設定ファイル", "设置文件"),
    ("Smoothing method", "平滑化の方法", "平滑方法"),
    ("Smoothing amount", "平滑化の強さ", "平滑程度"),
    ("Smoothing spline only: 0 passes through every point; higher is smoother.",
     "平滑化スプラインのみ: 0 はすべての点を通り、大きいほど滑らか。",
     "仅用于平滑样条: 0 经过每个点，数值越大越平滑。"),
    ("Automatic (like Excel)", "自動 (Excel と同じ)", "自动 (同 Excel)"),
    ("Cubic spline", "3 次スプライン", "三次样条"),
    ("Akima spline", "秋間スプライン", "Akima 样条"),
    ("Monotone (PCHIP, no overshoot)", "単調 (PCHIP、行き過ぎなし)", "单调 (PCHIP，无过冲)"),
    ("Smoothing spline (B-spline)", "平滑化スプライン (B スプライン)", "平滑样条 (B 样条)"),
    ("Custom minus column", "マイナス側のユーザー設定列", "自定义负偏差列"),
    ("(same as above)", "(上と同じ)", "(同上)"),
    ("X error column", "X 誤差の列", "X 误差列"),
    ("95% Confidence Interval", "95% 信頼区間", "95% 置信区间"),
    ("Custom (from columns)", "ユーザー設定 (列から)", "自定义 (来自列)"),
    ("Show 95% confidence band", "95% 信頼帯を表示", "显示 95% 置信带"),
    ("Custom equation", "ユーザー設定の式", "自定义公式"),
    ("Custom: x, your parameters (a, b, k…), + − * / ^,\nexp, ln, log10, sqrt, sin, cos, tan, abs.",
     "ユーザー設定: x、パラメーター (a, b, k…)、+ − * / ^、\nexp, ln, log10, sqrt, sin, cos, tan, abs。",
     "自定义: x、参数 (a, b, k…)、+ − * / ^、\nexp, ln, log10, sqrt, sin, cos, tan, abs。"),
    ("Gaussian", "ガウス", "高斯"),
    ("Lorentzian", "ローレンツ", "洛伦兹"),
    ("Voigt", "フォークト", "Voigt"),
    ("Sigmoid (4-parameter logistic)", "シグモイド (4 パラメーター ロジスティック)", "S 形 (四参数逻辑)"),
    ("Exponential decay with offset", "オフセット付き指数減衰", "带偏移的指数衰减"),
    ("Exponential rise to maximum", "最大値への指数上昇", "指数上升至最大值"),
    ("Michaelis-Menten", "ミカエリス・メンテン", "米氏方程"),
    ("Peak Fit (Deconvolution)", "ピーク フィット (分離)", "峰拟合 (解卷积)"),
    ("Peak Fit", "ピーク フィット", "峰拟合"),
    ("Peak shape", "ピーク形状", "峰形"),
    ("Number of peaks", "ピーク数", "峰数"),
    ("Find them", "自動検出", "自动查找"),
    ("Straight baseline", "直線ベースライン", "直线基线"),
    ("Show peak table", "ピーク表を表示", "显示峰表"),
    ("Same color as text", "文字と同じ色", "与文字同色"),
    ("Box Fill", "ボックスの塗りつぶし", "框填充"),
    ("Box Border", "ボックスの枠線", "框边框"),
    ("Corners", "角", "边角"),
    ("Rounded", "角丸", "圆角"),
    ("The selected elements have no options in common.",
     "選択した要素に共通のオプションはありません。", "所选元素没有共同的选项。"),
    ("Quick style", "クイック スタイル", "快速样式"),
    ("Plain (no frame)", "シンプル (枠なし)", "简洁 (无边框)"),
    ("Box", "枠", "方框"),
    ("Rounded box", "角丸の枠", "圆角框"),
    ("Box with shadow", "影付きの枠", "带阴影的框"),
    ("Shaded", "網かけ", "底纹"),
    ("Thin outline", "細い枠線", "细边框"),
    ("Show title", "タイトルを表示", "显示标题"),
    ("Title", "タイトル", "标题"),
    ("Columns", "列数", "列数"),
    ("Sample length", "見本の長さ", "图例线长度"),
    ("Entry spacing", "項目の間隔", "条目间距"),
    ("Reverse order", "逆順", "倒序"),
    ("Automatic (Group by column)", "自動 (グループ化の列)", "自动 (分组列)"),
    ("Style", "スタイル", "样式"),
    ("Layout", "レイアウト", "布局"),
]

TABLE: dict[str, dict[str, str]] = {
    "ja": {en: ja for en, ja, _zh in _ROWS},
    "zh": {en: zh for en, _ja, zh in _ROWS},
}

_SRC = "_i18n_src"  # dynamic property: the English text
_OUT = "_i18n_out"  # dynamic property: what we last set


def tr(text: str, lang: str | None = None) -> str:
    """``text`` in the current (or given) language; English if unknown."""
    lang = lang or (_translator.lang if _translator else DEFAULT)
    return TABLE.get(lang, {}).get(text, text)


class Translator(QObject):
    """App-wide event filter that translates widgets when they are shown."""

    def __init__(self, lang: str = DEFAULT) -> None:
        super().__init__()
        self.lang = lang if lang in LANGUAGES else DEFAULT

    # -- public ---------------------------------------------------------------

    def set_language(self, lang: str) -> None:
        self.lang = lang if lang in LANGUAGES else DEFAULT
        for w in QApplication.topLevelWidgets():
            self.translate_tree(w)

    def translate_tree(self, root: QWidget) -> None:
        self._widget(root)
        for w in root.findChildren(QWidget):
            self._widget(w)
        for a in root.findChildren(QAction):
            self._text(a, a.text, a.setText, "a")

    # -- event filter ---------------------------------------------------------

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget):
            try:
                self._widget(obj)
            except RuntimeError:  # widget being deleted
                pass
        return False

    # -- helpers --------------------------------------------------------------

    def _text(self, obj, get, set_, key: str = "") -> None:
        src_key, out_key = _SRC + key, _OUT + key
        current = get()
        src, out = obj.property(src_key), obj.property(out_key)
        if src is None or current != out:  # first time, or the app changed the text since
            src = current
        new = TABLE.get(self.lang, {}).get(src, src)
        obj.setProperty(src_key, src)
        obj.setProperty(out_key, new)
        if new != current:
            set_(new)

    def _widget(self, w: QWidget) -> None:
        if isinstance(w, QLabel):
            self._text(w, w.text, w.setText)
        elif isinstance(w, QAbstractButton) and not w.property("_i18n_skip"):
            self._text(w, w.text, w.setText)
        elif isinstance(w, QGroupBox):
            self._text(w, w.title, w.setTitle)
        elif isinstance(w, QTabBar) and not w.property("_i18n_skip"):
            for i in range(w.count()):
                self._text_tab(w, i)
        if isinstance(w, (QMenu, QMenuBar, QToolBar)) or w.isWindow():
            for a in w.actions():
                self._text(a, a.text, a.setText, "a")
        if isinstance(w, QMenu):
            m = w.menuAction()
            self._text(m, m.text, m.setText, "a")
        if w.isWindow() or isinstance(w, QDockWidget):
            self._text(w, w.windowTitle, w.setWindowTitle, "t")

    def _text_tab(self, bar: QTabBar, i: int) -> None:
        key = f"tab{i}"
        self._text(bar, lambda: bar.tabText(i), lambda t: bar.setTabText(i, t), key)


_translator: Translator | None = None


def install(app: QApplication, lang: str) -> Translator:
    """Start translating (call once, before building windows)."""
    global _translator
    if _translator is None:
        _translator = Translator(lang)
        app.installEventFilter(_translator)
    else:
        _translator.lang = lang if lang in LANGUAGES else DEFAULT
    return _translator


def current_language() -> str:
    return _translator.lang if _translator else DEFAULT


def set_language(lang: str) -> None:
    if _translator is not None:
        _translator.set_language(lang)
