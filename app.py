import json
import os
import re
import time
import unicodedata
from datetime import datetime
import pandas as pd
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
import streamlit as st
from google import genai
from google.genai import types

register_heif_opener()

st.set_page_config(page_title="学食2階カフェDX プロトタイプ v2.4", layout="wide")

DEFAULT_MENU_MASTER = [
    {
        "id": "M01",
        "name": "BIGメロンパン",
        "price": 600,
        "category": "菓子パン",
        "appearance": "非常に大きな丸型で表面に格子状のビスケット生地の網目がある",
        "desc": "シェアもできる特大サイズのサクサクメロンパン",
    },
    {
        "id": "M02",
        "name": "生チョコクリームパン",
        "price": 180,
        "category": "菓子パン",
        "appearance": "丸型または楕円形で表面に濃いチョコレート色のコーティングや線掛けがある",
        "desc": "濃厚な生チョコクリームがたっぷり入った人気パン",
    },
    {
        "id": "M03",
        "name": "発酵バタークロワッサン",
        "price": 170,
        "category": "食事パン",
        "appearance": "三日月形で何層にも折り重なったパイ状の焼き色",
        "desc": "何層にも重なるバターの豊かな香り",
    },
    {
        "id": "M04",
        "name": "クランベリー＆ホワイトチョコチップ",
        "price": 190,
        "category": "菓子パン",
        "appearance": "ねじり形状や細長い形で、赤いクランベリーと白いチョコチップが見える",
        "desc": "甘酸っぱいクランベリーとホワイトチョコの相性抜群",
    },
    {
        "id": "M05",
        "name": "3種ベリーのチーズブール",
        "price": 200,
        "category": "菓子パン",
        "appearance": "丸い白っぽい生地にベリーの赤色や粉糖がかかっている",
        "desc": "ベリーの酸味とクリームチーズの爽やかな味わい",
    },
    {
        "id": "M06",
        "name": "チョコケーキドーナツ",
        "price": 160,
        "category": "菓子パン",
        "appearance": "濃いココア色のリング型またはカップケーキ型の焼きドーナツ",
        "desc": "しっとり濃厚なチョコレート生地のドーナツ",
    },
    {
        "id": "M07",
        "name": "カフェモカマカロン",
        "price": 180,
        "category": "菓子パン",
        "appearance": "丸くこんもりした茶色系の甘いマカロン生地のパン",
        "desc": "ほろ苦いコーヒー風味のサクふわマカロンパン",
    },
    {
        "id": "M08",
        "name": "ハムチーズデニッシュ",
        "price": 200,
        "category": "惣菜パン",
        "appearance": "サクサクのデニッシュ生地にハムととろけたチーズが乗っている",
        "desc": "ランチにぴったりの定番惣菜デニッシュ",
    },
    {
        "id": "M09",
        "name": "ガーリックバターパン",
        "price": 180,
        "category": "惣菜パン",
        "appearance": "丸型または切り込み入りの生地にガーリックバターが染み込んでいる",
        "desc": "食欲をそそる香ばしいガーリックバター風味",
    },
    {
        "id": "M10",
        "name": "とろ〜り4種のチーズカレーパン",
        "price": 210,
        "category": "惣菜パン",
        "appearance": "丸型で表面にチーズやパン粉の焼き色がついたカレーパン",
        "desc": "スパイシーなカレーと4種のチーズがとろけ合う",
    },
]

if "menu_master" not in st.session_state:
    st.session_state.menu_master = pd.DataFrame(DEFAULT_MENU_MASTER)

if "published_items" not in st.session_state:
    st.session_state.published_items = []

if "detected_list" not in st.session_state:
    st.session_state.detected_list = []

if "crowd_votes" not in st.session_state:
    st.session_state.crowd_votes = {
        "🟢 空席あり（すぐ座れる）": 4,
        "🟡 やや混雑（残りわずか）": 2,
        "🔴 満席・レジ行列中": 0,
    }


def normalize_product_name(name: str) -> str:
    """表記ゆれ（全角半角・スペース・記号）を吸収して重複判定用のキーを作る"""
    s = unicodedata.normalize("NFKC", str(name)).lower()
    s = re.sub(r"[\s・＆&〜~ー\-（）()「」【】]", "", s)
    return s


def calc_box_area(box_2d: list) -> float:
    """バウンディングボックスの面積（大きく手前に写っているかどうかの指標）を算出"""
    if not box_2d or len(box_2d) != 4:
        return 0.0
    try:
        ymin, xmin, ymax, xmax = [float(v) for v in box_2d]
        return max(0.0, ymax - ymin) * max(0.0, xmax - xmin)
    except Exception:
        return 0.0


def crop_bread_from_box(image: Image.Image, box_2d: list) -> Image.Image:
    """Geminiの正規化座標 [ymin, xmin, ymax, xmax] を使い、隣のパンが映り込まないようタイトに切り抜く"""
    if not box_2d or len(box_2d) != 4:
        return image
    try:
        ymin, xmin, ymax, xmax = [float(v) for v in box_2d]
        w, h = image.size

        pad_y = (ymax - ymin) * 0.02
        pad_x = (xmax - xmin) * 0.02

        left = max(0, int(((xmin - pad_x) / 1000.0) * w))
        top = max(0, int(((ymin - pad_y) / 1000.0) * h))
        right = min(w, int(((xmax + pad_x) / 1000.0) * w))
        bottom = min(h, int(((ymax + pad_y) / 1000.0) * h))

        if right - left < 20 or bottom - top < 20:
            return image
        return image.crop((left, top, right, bottom))
    except Exception:
        return image


def deduplicate_detections(all_results: list) -> tuple[list, int]:
    """複数アングルの写真から検出された同一商品を自動統合し、より大きく綺麗に写っている方の切り抜きを採用する"""
    merged = {}
    dup_count = 0

    for item in all_results:
        matched_id = item.get("matched_id")
        norm_name = normalize_product_name(item.get("name", ""))
        dedup_key = f"ID:{matched_id}" if matched_id and str(matched_id) != "None" else f"NAME:{norm_name}"

        area = calc_box_area(item.get("box_2d"))
        item["_box_area"] = area

        if dedup_key not in merged:
            item["_source_images"] = [item.get("_source_image_idx", 0) + 1]
            merged[dedup_key] = item
        else:
            dup_count += 1
            existing = merged[dedup_key]
            src_num = item.get("_source_image_idx", 0) + 1
            if src_num not in existing["_source_images"]:
                existing["_source_images"].append(src_num)

            if area > existing.get("_box_area", 0):
                existing["_cropped_image"] = item.get("_cropped_image")
                existing["_box_area"] = area
                existing["box_2d"] = item.get("box_2d")

            if existing.get("price") == 180 and item.get("price") not in (None, 180):
                existing["price"] = item.get("price")

    return list(merged.values()), dup_count


def analyze_shelf_image(api_key: str, image: Image.Image, master_df: pd.DataFrame, image_idx: int) -> list:
    """1枚の写真から写っている全種類のパンと単体タイト座標（box_2d）を一括認識する"""
    client = genai.Client(api_key=api_key)
    master_json = master_df.to_json(orient="records", force_ascii=False)

    prompt = f"""
    あなたは大学内カフェの品出し補助AIです。
    アップロードされた店舗陳列棚の画像を解析し、現在販売されている【すべての種類のパン・焼き菓子】を抽出してください。

    【重要な解析ルール】
    1. 陳列棚に置かれている「プライスカード（値札・手書きPOP）」の文字が読み取れる場合は、その商品名・価格を最優先で読み取ってください。
    2. プライスカードが読めない・隠れているパンについては、以下の「店舗の仮想メニュー表（マスターデータ）」の appearance（見た目の特徴）と照合して特定してください。
    3. 背景の壁面イラスト、季節の装飾（サンタ・雪だるま・トナカイ等）、ドリンクの宣伝ポスター、トング・ナプキン・空のカゴ等は【絶対に商品として抽出しないでください】。
    4. 同じ種類のパンが複数個並んでいる場合は、種類ごとに1件にまとめてください。
    5. 【box_2d の厳密な指定方法】
       - 同じ種類のパンが複数個並んでいる場合でも、グループ全体ではなく**「手前にあって障害物に隠れていない代表的なパン1個単体」の輪郭ぴったり**をタイトに囲んでください。
       - 隣り合う別種類のパン、プライスカード（値札）、トング、トレイの縁が枠内に極力入らないように、パン本体のみを正確に [ymin, xmin, ymax, xmax]（0〜1000の整数）で指定してください。

    【店舗の仮想メニュー表】
    {master_json}

    【出力ルール】
    余計な挨拶や説明は一切書かず、以下のJSON配列（リスト）だけを出力してください。
    [
      {{
        "is_in_master": true または false,
        "matched_id": "一致したメニューのid（例：M01。該当なしの場合は null）",
        "name": "商品名（プライスカードまたはメニュー表の正確な名称）",
        "price": 180,
        "category": "カテゴリー（「菓子パン」「惣菜パン」「食事パン」「サンドイッチ」「日替わり・限定」のいずれか）",
        "desc": "一言紹介文（メニュー表にあればそのdesc、なければ25文字以内の魅力的な紹介文）",
        "box_2d": [ymin, xmin, ymax, xmax]
      }}
    ]
    """

    candidate_models = [
        "gemini-2.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
    ]

    last_error = None
    for model_name in candidate_models:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[image, prompt],
                config=types.GenerateContentConfig(temperature=0.1),
            )
            raw_text = response.text.strip()
            match = re.search(r"\[.*\]", raw_text, re.DOTALL)
            parsed = json.loads(match.group(0)) if match else json.loads(raw_text)
            for item in parsed:
                item["_source_image_idx"] = image_idx
                item["_cropped_image"] = crop_bread_from_box(image, item.get("box_2d"))
            return parsed
        except Exception as e:
            last_error = e
            err_msg = str(e)
            if "API_KEY_INVALID" in err_msg or "API key not valid" in err_msg:
                raise e
            time.sleep(0.5)
            continue

    raise last_error


def get_crowd_forecast(hour_float: float) -> tuple[str, str, str]:
    """アンケート調査（n=57）の利用時間帯データに基づく自動混雑予測"""
    if 10.0 <= hour_float < 10.67:
        return "🟢 空席余裕あり（予測混雑度：20%）", "success", "朝イチの焼きたてが並び始める狙い目の時間帯です。"
    elif 10.67 <= hour_float < 12.15:
        return "🟡 やや利用あり（予測混雑度：45%）", "info", "2限空きコマ利用（25.8%）がありますが、席には余裕があります。昼休み前の購入がおすすめ！"
    elif 12.15 <= hour_float < 13.17:
        return "🔴 昼休みピーク混雑中（予測混雑度：90%）", "error", "利用者の80.6%が集中する時間帯です。13:10以降の来店またはテイクアウトがスムーズです。"
    elif 13.17 <= hour_float < 14.83:
        return "🟢 空席あり（予測混雑度：25%）", "success", "昼休みが終わり落ち着いています。ゆっくり座って利用できます。"
    elif 14.83 <= hour_float <= 15.5:
        return "🟢 空席あり・売り切れ注意（予測混雑度：20%）", "warning", "閉店間際のため空いていますが、人気商品は完売している場合があります。"
    else:
        return "⚪ 営業時間外（10:00〜15:30営業）", "info", "翌営業日の10:00より順次焼き上がり情報を公開します。"


# --- サイドバー設定 ---
with st.sidebar:
    st.header("⚙️ プロトタイプ設定")
    api_key = st.text_input(
        "Gemini APIキーを入力",
        type="password",
        value=os.environ.get("GEMINI_API_KEY", ""),
        help="Google AI Studioで取得したキーを入力してください",
    )

    st.divider()
    st.subheader("🕒 混雑予測シミュレーション")
    st.caption("デモ発表時に時間帯を変えて混雑予測の変化を見せられます。")
    use_demo_time = st.checkbox("デモ用の仮想時刻を使う", value=True)
    if use_demo_time:
        demo_hour = st.slider(
            "仮想時刻（10:00 〜 15:30）",
            min_value=10.0,
            max_value=15.5,
            value=11.8,
            step=0.1,
            format="%.1f時",
        )
        h = int(demo_hour)
        m = int((demo_hour - h) * 60)
        st.caption(f"現在の設定時刻：**{h:02d}:{m:02d}**")
    else:
        now = datetime.now()
        demo_hour = now.hour + now.minute / 60.0

    st.divider()
    st.subheader("📋 仮想メニュー表（外観特徴付き）")
    st.caption("「appearance」を編集すると店舗独自のパン形状も認識できます。")
    edited_df = st.data_editor(
        st.session_state.menu_master,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
    )
    st.session_state.menu_master = edited_df

# --- メイン画面 ---
st.title("🥐 学食2階カフェDX：ゼロ・オペレーション型Webアプリ v2.4")
st.markdown("複数アングル写真の重複自動統合＆パン単体タイト切り抜きに対応した実証デモ画面です。")

col_staff, col_student = st.columns([1.05, 1.15], gap="large")

# ==========================================
# 左カラム：店舗スタッフ用画面（低負荷設計）
# ==========================================
with col_staff:
    st.subheader("👩‍🍳 店舗スタッフ用：かんたん品出し登録")
    st.info("別方向から撮った写真を複数枚同時にアップロードしても、同じパンは自動で1件に統合されます。")

    tab_ai, tab_preset = st.tabs(["📸 写真から一括AI登録", "⚡ 定番セットワンタップ登録"])

    with tab_ai:
        uploaded_files = st.file_uploader(
            "パンの画像をアップロード（HEIC / JPG / PNG / WebP対応・複数枚選択可）",
            type=["jpg", "jpeg", "png", "webp", "heic", "heif"],
            accept_multiple_files=True,
        )

        loaded_images = []
        if uploaded_files:
            cols_preview = st.columns(min(len(uploaded_files), 3))
            for i, f in enumerate(uploaded_files):
                img = Image.open(f)
                try:
                    img = ImageOps.exif_transpose(img)
                except Exception:
                    pass
                loaded_images.append(img)
                cols_preview[i % 3].image(img, caption=f"元写真 {i + 1}", use_container_width=True)

            if st.button("✨ 写真内のパンをすべてAIで一括認識＆重複統合", type="primary", use_container_width=True):
                if not api_key:
                    st.error("左側のサイドバーに Gemini APIキーを入力してください。")
                else:
                    all_results = []
                    with st.spinner(f"{len(loaded_images)}枚の写真からパン1個ずつをタイトに切り抜き・重複統合中..."):
                        try:
                            for idx_img, img_obj in enumerate(loaded_images):
                                res_list = analyze_shelf_image(
                                    api_key, img_obj, st.session_state.menu_master, idx_img
                                )
                                all_results.extend(res_list)

                            deduped_list, dup_count = deduplicate_detections(all_results)
                            st.session_state.detected_list = deduped_list
                            st.session_state.last_dup_count = dup_count
                        except Exception as e:
                            st.error(f"エラーが発生しました: {e}")

        if st.session_state.detected_list:
            dup_msg = ""
            if st.session_state.get("last_dup_count", 0) > 0:
                dup_msg = f"（別アングルで重複した {st.session_state.last_dup_count}件は自動統合しました）"
            st.success(f"🤖 合計 {len(st.session_state.detected_list)}種類のパンを検出しました！{dup_msg}")

            master_df = st.session_state.menu_master
            option_labels = ["🤖 AIの判定結果をそのまま使う"] + [
                f"{row['id']}: {row['name']}（¥{row['price']}）"
                for _, row in master_df.iterrows()
            ]

            items_to_publish = []
            for idx, res in enumerate(st.session_state.detected_list):
                with st.container(border=True):
                    c_crop, c_edit = st.columns([1, 2.2])
                    cropped_img = res.get("_cropped_image")
                    with c_crop:
                        if cropped_img is not None:
                            st.image(cropped_img, caption="単体切り抜き", use_container_width=True)

                    with c_edit:
                        src_nums = res.get("_source_images", [res.get("_source_image_idx", 0) + 1])
                        src_badges = " ".join([f"`写真{n}`" for n in src_nums])
                        st.markdown(f"**検出 #{idx + 1}：{res.get('name', '不明')}** {src_badges}")

                        selected_option = st.selectbox(
                            f"🔄 違う場合はマスターから選択（#{idx + 1}）",
                            options=option_labels,
                            index=0,
                            key=f"sel_{idx}",
                        )

                        if selected_option == "🤖 AIの判定結果をそのまま使う":
                            d_name = res.get("name", "")
                            try:
                                d_price = int(res.get("price", 180))
                            except Exception:
                                d_price = 180
                            d_cat = res.get("category", "菓子パン")
                            d_desc = res.get("desc", "")
                        else:
                            selected_id = selected_option.split(":")[0]
                            matched_row = master_df[master_df["id"] == selected_id].iloc[0]
                            d_name = matched_row["name"]
                            d_price = int(matched_row["price"])
                            d_cat = matched_row["category"]
                            d_desc = matched_row["desc"]

                        c1, c2 = st.columns([2, 1])
                        f_name = c1.text_input("商品名", value=d_name, key=f"name_{idx}")
                        f_price = c2.number_input("価格（円）", value=d_price, step=10, key=f"price_{idx}")
                        include_flag = st.checkbox("この商品を公開リストに含める", value=True, key=f"inc_{idx}")

                    if include_flag:
                        items_to_publish.append(
                            {
                                "name": f_name,
                                "price": f_price,
                                "category": d_cat,
                                "desc": d_desc,
                                "image": cropped_img,
                                "time": datetime.now().strftime("%H:%M"),
                                "sold_out": False,
                            }
                        )

            if st.button("📢 チェックした商品を学生画面へ一括公開する", type="primary", use_container_width=True):
                existing_map = {
                    normalize_product_name(it["name"]): i
                    for i, it in enumerate(st.session_state.published_items)
                }
                added_count = 0
                updated_count = 0

                for item in reversed(items_to_publish):
                    norm_k = normalize_product_name(item["name"])
                    if norm_k in existing_map:
                        target_idx = existing_map[norm_k]
                        st.session_state.published_items[target_idx] = item
                        updated_count += 1
                    else:
                        st.session_state.published_items.insert(0, item)
                        existing_map = {
                            normalize_product_name(it["name"]): i
                            for i, it in enumerate(st.session_state.published_items)
                        }
                        added_count += 1

                st.session_state.detected_list = []
                st.toast(f"新規公開 {added_count}件・情報更新 {updated_count}件を反映しました！")
                st.rerun()

    with tab_preset:
        st.write("撮影する時間がない朝や定番ラインナップの日は、ボタン1つで一括公開できます。")
        selected_presets = st.multiselect(
            "本日並んでいる定番メニューを選択",
            options=st.session_state.menu_master["name"].tolist(),
            default=["生チョコクリームパン", "発酵バタークロワッサン", "ハムチーズデニッシュ"],
        )
        if st.button("⚡ 選択した定番メニューを一括公開", use_container_width=True):
            for p_name in reversed(selected_presets):
                row = st.session_state.menu_master[st.session_state.menu_master["name"] == p_name].iloc[0]
                st.session_state.published_items.insert(
                    0,
                    {
                        "name": row["name"],
                        "price": int(row["price"]),
                        "category": row["category"],
                        "desc": row["desc"],
                        "image": None,
                        "time": datetime.now().strftime("%H:%M"),
                        "sold_out": False,
                    },
                )
            st.toast(f"定番メニュー{len(selected_presets)}件を一括公開しました！")
            st.rerun()

# ==========================================
# 右カラム：学生用画面（インストール不要Web閲覧）
# ==========================================
with col_student:
    st.subheader("📱 学生用画面：2階カフェ リアルタイム状況")

    status_title, status_level, status_advice = get_crowd_forecast(demo_hour)
    if status_level == "success":
        st.success(f"**{status_title}**\n\n{status_advice}")
    elif status_level == "error":
        st.error(f"**{status_title}**\n\n{status_advice}")
    elif status_level == "warning":
        st.warning(f"**{status_title}**\n\n{status_advice}")
    else:
        st.info(f"**{status_title}**\n\n{status_advice}")

    with st.container(border=True):
        st.markdown("**🙋‍♂️ カフェにいる学生のリアルタイム空席レポート（1タップ協力）**")
        votes = st.session_state.crowd_votes
        total_votes = sum(votes.values())
        top_status = max(votes, key=votes.get) if total_votes > 0 else "データなし"
        st.caption(f"直近の現地レポート最多：**{top_status}**（計{total_votes}件の報告）")

        v1, v2, v3 = st.columns(3)
        if v1.button(f"🟢 空席あり ({votes['🟢 空席あり（すぐ座れる）']})", use_container_width=True):
            st.session_state.crowd_votes["🟢 空席あり（すぐ座れる）"] += 1
            st.toast("現地レポートをありがとうございます！")
            st.rerun()
        if v2.button(f"🟡 やや混雑 ({votes['🟡 やや混雑（残りわずか）']})", use_container_width=True):
            st.session_state.crowd_votes["🟡 やや混雑（残りわずか）"] += 1
            st.toast("現地レポートをありがとうございます！")
            st.rerun()
        if v3.button(f"🔴 満席 ({votes['🔴 満席・レジ行列中']})", use_container_width=True):
            st