<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/flitli-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/flitli-logo-light.png">
    <img src="assets/flitli-logo-light.png" alt="Flitli" width="440">
  </picture>
</h1>

<p align="center"><b>अपनी भाषा में बोलिए। बाक़ी काम आपका कंप्यूटर करेगा।</b></p>

<p align="center"><a href="README.md">English</a> · हिन्दी</p>

> यह [README.md](README.md) के शुरुआती हिस्से का हिन्दी अनुवाद है। पूरी और सबसे नई जानकारी अंग्रेज़ी README में है। अनुवाद में कोई ग़लती दिखे तो पहले अंग्रेज़ी फ़ाइल देखें, फिर यहाँ सुधारें।

Flitli आपके कंप्यूटर के लिए एक open-source voice agent है। हिन्दी, तमिल, बांग्ला, Hinglish या 22 अनुसूचित भारतीय भाषाओं में से किसी में भी, या अंग्रेज़ी में, बताइए कि क्या करना है, और Flitli वह काम कर देता है: फ़ाइल बनाना, फ़ोटो छाँटना, document बदलना, वेब फ़ॉर्म भरना। फिर वह आपकी भाषा में बताता है कि उसने क्या किया।

यह उन लोगों के लिए बना है जो तकनीकी नहीं हैं। उन्हें कभी terminal, command या model का नाम देखने की ज़रूरत नहीं पड़ती। अंदर से Flitli जहाँ हो सके command line और browser के text से काम करता है, क्योंकि यह screenshots पढ़ने से तेज़ और कहीं सस्ता है।

यह किसी भी AI model के साथ चलता है: Claude (default, `claude-haiku-5-5`, सबसे तेज़ Claude), OpenAI, Gemini, Sarvam, DeepSeek, Kimi, Mistral, Grok, MiniMax, Azure, Amazon Bedrock या Google Cloud Vertex AI पर चलने वाले models, OpenRouter पर कोई भी model, या Ollama के साथ आपके अपने कंप्यूटर पर चलने वाला मुफ़्त model।

> **स्थिति: शुरुआती preview.** Flitli अभी नया है और तेज़ी से बदल रहा है। कुछ टूटे तो कृपया [issue खोलें](https://github.com/harshbopaliya/flitli/issues)।

## आज क्या काम करता है

| हिस्सा | स्थिति |
|---|---|
| `flitli do`: काम लिखिए या बोलिए; यह shell commands, apps की command line और browser से पूरा होता है | preview |
| सभी 22 अनुसूचित भारतीय भाषाओं, Hinglish और अंग्रेज़ी में बोलकर काम देना (Sarvam) | preview |
| 11 भारतीय भाषाओं और अंग्रेज़ी में बोलकर जवाब (Sarvam) | preview |
| 20 model providers, cloud और local | काम करता है |
| आपके folders का local index, ताकि "मेरा resume ढूँढो" तुरंत मिले | काम करता है |
| किसी भी Windows app में screen agent: app के buttons और fields पढ़ता है, number से click करता है, screenshot सिर्फ़ ज़रूरत पर | preview |
| वह क्या कर रहा है, दिखता है: उड़ती तितली के साथ गुलाबी तीर, click की लहरें, अक्षर-दर-अक्षर typing, हर कदम का caption, चमकता screen किनारा | preview |
| बिना model call के तुरंत होने वाले commands ("scroll down", "ctrl s dabao") | preview |
| हर monitor पर windows और settings तुरंत ("4 windows banao", "dusri screen pe le jao", "awaaz kam karo"), Windows | preview |
| voice layer का चुनाव: Sarvam, Gemini Live या OpenAI live | preview |
| एक live talker तुरंत जवाब देता है और काम agent को सौंपता है; आप बोलकर उसे सुधार या रोक सकते हैं (two lanes) | preview |
| कामों के बीच हमेशा सुनता है: बस बोलिए, click की ज़रूरत नहीं (`flitli live --always-listen`) | preview |
| काम करते हुए हर talker पर एक सेकंड में जवाब (Skydive जैसी speed) | [roadmap पर](ROADMAP.md) |
| एक-click installer | [roadmap पर](https://github.com/harshbopaliya/flitli/issues/5) |

## शुरू कैसे करें

Windows, macOS या Linux पर Python 3.11 या उससे नया:

```bash
git clone https://github.com/harshbopaliya/flitli && cd flitli
python -m venv .venv
source .venv/bin/activate           # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[voice]"
```

भारतीय भाषाओं की speech के लिए एक key और एक model के लिए एक key (अंग्रेज़ी README के [Models](README.md#models) में दिया कोई भी model चलेगा) `.env` नाम की फ़ाइल में रखिए, उसी folder में जहाँ से आप Flitli चलाते हैं, या `~/.config/flitli/.env` में। [`.env.example`](.env.example) की copy बनाइए, उसमें हर key और setting का नाम छोटे से explanation के साथ है, और अपनी keys भर दीजिए। Git `.env` को नज़रअंदाज़ करता है, इसलिए यह आपके कंप्यूटर से बाहर नहीं जाती:

```bash
cp .env.example .env                # Windows PowerShell: copy .env.example .env
```

```bash
SARVAM_API_KEY=...
ANTHROPIC_API_KEY=...
```

Environment variables भी चलते हैं, और फ़ाइल से ऊपर माने जाते हैं। देखिए Flitli को क्या मिला:

```bash
flitli doctor
flitli models                       # list the models your configured keys can use
```

फिर बस `flitli` चलाइए और एक के बाद एक काम लिखिए, या एक बार में पूछिए:

```bash
flitli
flitli do "मेरे Downloads के सारे PDF एक नए फ़ोल्डर में डाल दो"
flitli do --voice --speak                                  # speak the task, hear the answer
flitli do --provider sarvam:sarvam-105b "Desktop par hello.py banao jo Namaste print kare"
flitli do --provider ollama:qwen3 "convert report.docx in Documents to PDF"   # free, on your computer
```

या Flitli को screen पर रखिए और बस उससे बात कीजिए:

```bash
flitli live
```

बिना keys के पहले देखना है? `flitli live --demo` pointer का एक scripted tour दिखाता है: कुछ भी click या type नहीं होता।

सिर्फ़ Flitli का छोटा सा icon दिखता है, नीचे दाएँ कोने में, हर app के ऊपर। उस पर click कीजिए (या किसी भी app से Ctrl+Alt+O दबाइए) और बोलिए; आप रुकते हैं तो वह सुनना बंद कर देता है (वह आपके कमरे की आवाज़ सीख लेता है, इसलिए पंखा या traffic उसे सुनते नहीं रखते), काम करता है और वाक्य-दर-वाक्य बोलकर जवाब देता है। जवाब के बीच में बोलिए तो वह तुरंत रुकता है और आपकी बात को अगला काम मानता है; headphones उसकी अपनी आवाज़ को microphone से दूर रखते हैं, और `--no-barge-in` इसे बंद करता है। icon के चारों ओर एक पतली ring बताती है कि वह सुन रहा है, काम कर रहा है या बोल रहा है। जब उसे आपकी हाँ चाहिए तो वह बोलकर पूछता है; "haan" या "nahi" कहिए (या हाँ के लिए icon पर click कीजिए)। screen पर काम करते समय सब दिखता है: तितली वाला नारंगी तीर हर जगह उड़कर जाता है, हर click पर लहर दिखती है, type होता text एक bubble में दिखता है, caption मौजूदा कदम बताता है और screen का किनारा चमकता है। वह पहले से खुला app दोबारा इस्तेमाल करता है, नया app खोलने से पहले एक बार पूछता है, आपके खुले काम की जगह नए tab में type करता है, और आपका खोला हुआ कुछ भी बिना पूछे बंद नहीं करता। रोकने के लिए mouse हिलाइए, icon पर click कीजिए, या दो बार Esc दबाइए। icon पर right-click करके काम लिखिए, **Always listen** चालू या बंद कीजिए, या Flitli को बंद कीजिए। `flitli live --always-listen` (या `always_listen = true`) के साथ पहले click करने की ज़रूरत नहीं: कामों के बीच microphone खुला रहता है और आप बस बोलते हैं। पूरा बोला हुआ काम सुनने से पहले कुछ नहीं भेजा जाता; खाँसी, पंखा या traffic कोई काम शुरू नहीं करते, और Flitli के काम करते या बोलते समय वह सुनना बंद रखता है।

आगे की जानकारी, जैसे talker और doer (two lanes), हर भाषा का talker, models, privacy और roadmap, अंग्रेज़ी [README.md](README.md) में है।
