from bhashadrive.local_ai.hinglish import is_hindi, to_devanagari


def test_romanised_hindi_reply_is_spoken_in_hindi():
    assert is_hindi("AC chalu kar diya.")
    assert is_hindi("Theek hai. Main das minute tak nahi poochungi.")
    assert is_hindi("नमस्ते!")


def test_english_replies_stay_english():
    assert not is_hindi("Fan speed 3.")
    assert not is_hindi("Door unlocked. Do not disturb.")  # words Hindi shares with English
    assert not is_hindi("Navigating to the nearest dhaba", "en")


def test_short_reply_of_shared_words_uses_the_cockpit_language():
    assert not is_hindi("Indicator band.")
    assert is_hindi("Indicator band.", "hi")


def test_hindi_words_become_devanagari_and_english_words_stay():
    assert to_devanagari("AC chalu kar diya, fan speed 3.") == "AC चालू कर दिया, fan speed 3."
    assert to_devanagari("Theek hai!") == "ठीक है!"
