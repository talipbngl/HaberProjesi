import feedparser
import requests
from bs4 import BeautifulSoup
import time
import os
from dotenv import load_dotenv
from openai import OpenAI
import sqlite3 # <<< YENİ: Veritabanı için
import pandas as pd # <<< YENİ: Excel için
from datetime import datetime # <<< YENİ: Dosya adına tarih eklemek için

# --- API Anahtarı ve OpenAI Kurulumu (Değişiklik yok) ---
load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY: print("HATA: OPENAI_API_KEY bulunamadı..."); exit()
try:
    client = OpenAI(api_key=OPENAI_API_KEY)
    print("OpenAI (ChatGPT) API başarıyla yapılandırıldı.")
except Exception as e: print(f"HATA: OpenAI API yapılandırılamadı. {e}"); exit()
# -----------------------------------------------

# --- YENİ: Veritabanı Fonksiyonları ---
DB_NAME = 'haber_arsivi.db'

def initialize_db():
    """ Veritabanı dosyasını ve tabloyu oluşturur (eğer yoksa). """
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        # 'processed_links' adında bir tablo oluşturuyoruz, 'link' sütunu TEKİL olacak (aynı link tekrar eklenemez)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS processed_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                link TEXT UNIQUE NOT NULL,
                processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        conn.commit()
        conn.close()
        print(f"Veritabanı '{DB_NAME}' hazır.")
    except Exception as e:
        print(f"HATA: Veritabanı başlatılamadı! {e}")
        exit()

def is_link_processed(link):
    """ Verilen linkin veritabanında olup olmadığını kontrol eder. """
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        # link'e göre bir kayıt var mı diye bakıyoruz
        cursor.execute("SELECT 1 FROM processed_links WHERE link = ?", (link,))
        result = cursor.fetchone() # Eğer kayıt varsa (None değilse) True döndürür
        conn.close()
        return result is not None
    except Exception as e:
        print(f"  -> UYARI: Veritabanı kontrolü başarısız oldu ({link}). Muhtemelen yeni olarak işlenecek. Hata: {e}")
        return False # Hata olursa, sanki işlenmemiş gibi davranalım

def add_link_to_db(link):
    """ Verilen linki veritabanına ekler. """
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        # link'i tabloya ekliyoruz
        cursor.execute("INSERT INTO processed_links (link) VALUES (?)", (link,))
        conn.commit()
        conn.close()
    except sqlite3.IntegrityError:
        # Eğer link zaten varsa (UNIQUE kısıtlaması nedeniyle), sessizce geç
        pass
    except Exception as e:
        print(f"  -> UYARI: Link veritabanına eklenemedi ({link}). Hata: {e}")
# -----------------------------------------------


def get_news_from_rss(rss_url):
    """ (Adım 1 - Değişiklik yok) """
    print(f"\nRSS kaynağına bağlanılıyor: {rss_url}")
    try:
        feed = feedparser.parse(rss_url)
        if feed.status != 200: return []
    except Exception as e: return []
    haber_listesi = []
    if not feed.entries: return []
    print(f"Toplam {len(feed.entries)} adet haber bulundu. Ayıklanıyor...")
    for entry in feed.entries:
        if entry.title and entry.link:
            haber_listesi.append({'baslik': entry.title, 'link': entry.link})
    return haber_listesi


def get_article_text(url):
    """ (Adım 2 - Değişiklik yok) """
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0;...)'}
    print(f"  -> Metin çekiliyor: {url}")
    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
    except requests.RequestException as e:
        print(f"  -> Hata: Haber metni çekilemedi. {e}")
        return None
    html_content = response.text
    soup = BeautifulSoup(html_content, 'html.parser')
    potential_containers = [{'name': 'div', 'attrs': {'class_': 'detay-icerik'}}, {'name': 'div', 'attrs': {'class_': 'article-body'}}]
    article_container = None
    for container in potential_containers:
        article_container = soup.find(container['name'], **container['attrs'])
        if article_container: break
    if not article_container: print("  -> Hata: Haber metni kalıbı bulunamadı."); return None
    paragraflar = article_container.find_all('p')
    if not paragraflar: print("  -> Uyarı: <p> paragrafı yok."); return None
    full_text = " ".join([p.text.strip() for p in paragraflar])
    if len(full_text) < 150: print("  -> Uyarı: Metin çok kısa."); return None
    return full_text.strip()


def summarize_text_with_openai(text_to_summarize):
    """ (Adım 3 - Değişiklik yok) """
    system_prompt = "Sen, haber metinlerini analiz edip 1-2 cümlelik tarafsız özetler çıkaran bir haber editörüsün."
    user_prompt = f"Aşağıdaki haber metnini, en önemli bilgileri içerecek şekilde, 1 uzun cümle veya 2 kısa cümle olarak özetle:\n\nMETİN:\n{text_to_summarize}"
    print("  -> Metin OpenAI'ye gönderiliyor (Özet bekleniyor)...")
    try:
        response = client.chat.completions.create(
            model="gpt-3.5-turbo",
            messages=[{"role": "system", "content": system_prompt},{"role": "user", "content": user_prompt}],
            temperature=0.3
        )
        summary = response.choices[0].message.content.strip()
        return summary
    except Exception as e:
        print(f"  -> HATA: YZ'den özet alınamadı. {e}")
        return None

# --- Ana Programı Çalıştırma (V2.0 - FİNAL) ---
if __name__ == "__main__":

    # Önce veritabanını hazırla
    initialize_db()

    HEDEF_RSS_URL = "https://www.aa.com.tr/tr/rss/default?cat=gundem"

    # Adım 1: Linkleri çek
    all_haberler = get_news_from_rss(HEDEF_RSS_URL)

    # İşlenecek YENİ haberleri saklamak için boş bir liste
    processed_data_for_excel = []
    yeni_haber_sayaci = 0

    if all_haberler:
        print(f"\n--- Haberler İşleniyor ({len(all_haberler)} adet haber kontrol edilecek) ---\n")

        # BU SEFER TÜM HABERLERİ KONTROL EDELİM (ilk 2 ile sınırlamayalım)
        for haber in all_haberler:
            haber_linki = haber['link']

            # <<< YENİ: Hafıza Kontrolü >>>
            if is_link_processed(haber_linki):
                print(f"-> ATLANDI: Bu haber daha önce işlenmiş: {haber_linki}")
                continue # Bu haberi atla, sonraki habere geç
            # <<< Hafıza Kontrolü Bitti >>>

            # Eğer buraya geldiysek, bu YENİ bir haberdir
            yeni_haber_sayaci += 1
            print(f"\n[YENİ HABER #{yeni_haber_sayaci}]")
            print(f"BAŞLIK: {haber['baslik']}")
            print(f"LINK: {haber_linki}")

            time.sleep(1)

            # Adım 2: Metni çek
            metin = get_article_text(haber_linki)

            if metin:
                # Adım 3: Metni Özetle
                ozet = summarize_text_with_openai(metin)

                if ozet:
                    print("\n--- YAPAY ZEKA ÖZETİ (ChatGPT) ---")
                    print(ozet)
                    print("----------------------------------\n")
                    # <<< YENİ: Excel için veriyi sakla >>>
                    processed_data_for_excel.append({
                        'Başlık': haber['baslik'],
                        'Link': haber_linki,
                        'Özet': ozet
                    })
                    # <<< Excel Verisi Bitti >>>

                    # <<< YENİ: Linki veritabanına ekle >>>
                    add_link_to_db(haber_linki)
                    # <<< Veritabanı Kaydı Bitti >>>

                else:
                    print("Bu haber için özet oluşturulamadı.")
            else:
                print("Bu haberden metin alınamadı.")

            print("-" * 30)

        print(f"\nTarama tamamlandı. {yeni_haber_sayaci} adet YENİ haber işlendi.")

        # <<< YENİ: Excel'e Yazma Adımı >>>
        if processed_data_for_excel:
            try:
                # pandas DataFrame oluştur
                df = pd.DataFrame(processed_data_for_excel)

                # Dosya adını o anki tarih ve saatle oluştur (örn: Haberler_2025-10-28_14-30.xlsx)
                timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
                excel_filename = f"Haberler_{timestamp}.xlsx"

                # DataFrame'i Excel dosyasına yaz (index'i yazma)
                df.to_excel(excel_filename, index=False, engine='openpyxl')
                print(f"\nBaşarılı! Yeni haberler '{excel_filename}' dosyasına kaydedildi.")

            except Exception as e:
                print(f"\nHATA: Excel dosyası oluşturulamadı! {e}")
        else:
            print("\nExcel'e yazılacak yeni haber bulunamadı.")
        # <<< Excel Yazma Bitti >>>

    else:
        print("Hiç haber bulunamadı.")