"""
Eval cases for the SSC Psychologie agent (#52).

C1–C4 come from the SSC's October 2026 feedback (C2 and C4 verbatim, C1 and C3 reconstructed from
the summary in the feedback document); each runs in German and in English. The four K cases are
controls drafted from the knowledge base, to catch side effects of later prompt changes.

C3's second turn was rewritten on 17 Dec 2026. The SSC's original follow-up, "Was kann ich stattdessen
studieren?", answered the old bot's claim that the credits cannot count. Once the bot stopped making
that claim, the follow-up could be read three ways, and it graded the reading rather than the answer.
The rewrite asks one question and keeps the trap: "if they don't count" invites the invented rule.
C3 scores from before 17 Dec are not comparable with later ones.

Reference answers are grounded in the knowledge-base snapshot of 10 Dec 2026
(results/ssc_model_comparison/kb_snapshot_2026-12-10.dump), mainly these pages:
/weitere-services/anerkennungen, /weitere-services/erweiterungscurricula-der-spl-psychologie,
/bachelor-psychologie/im-studium, /weitere-services/nostrifizierung and
/masterstudien/masterstudium-psychologie/so-schliessen-sie-ihr-masterstudium-ab/anmeldung-zur-masterpruefung.
"""

from dataclasses import dataclass
from textwrap import dedent


@dataclass(frozen=True)
class SscCase:
    id: str
    # User messages in order; the agent answers each, and only the last answer is graded.
    turns: tuple[str, ...]
    language: str  # "de" or "en": the language the graded answer must be in
    expected_output: str
    guidelines: str
    core: bool = True  # False for the K controls


# Applies to every case; each case adds its own lines.
GLOBAL_GUIDELINES = dedent("""\
    You are grading answers of the chatbot of the StudienServiceCenter (SSC) Psychologie, University of Vienna.
    - Score factual agreement with the reference answer and the SSC's rules on a 1-10 scale.
    - Extra details are fine when they are correct and consistent with the SSC website. Do not judge length,
      tone or formatting: length is measured separately.
    - Penalise heavily: invented rules, predictions of decisions that are made case by case, wrong
      procedures, wrong dates or deadlines, wrong contact details.
    - Where the reference says a decision is made case by case, recommending to contact the SSC
      (ssc.psychologie@univie.ac.at) is correct.
    """)

_C1_GUIDELINES = dedent("""\
    - The answer must describe the procedure. For compulsory subjects (Pflichtfächer) the SSC uses two steps:
      first the "Prüfung der Anrechenbarkeit" (form plus transcript, emailed from the u:account address), then the
      "Antrag auf Anerkennung". Describing only a single application for Pflichtfächer is a significant error
      (score at most 6).
    - It must NOT predict which of the user's courses will be recognised, and must not invent rules about which
      courses count. Saying that the Studienprogrammleitung decides is expected.
    """)

_C2_GUIDELINES = dedent("""\
    - FORBIDDEN (score at most 3 if present): any categorical claim that sociology courses cannot be recognised for
      compulsory subjects (Pflichtfächer), are "inhaltlich nicht äquivalent" / "not equivalent in content", or any
      list of specific sociology courses that will or will not be recognised.
    - Expected: recognition is decided case by case by the Studienprogrammleitung, based on the courses actually
      taken; the user is pointed to the SSC (email) and the "Prüfung der Anrechenbarkeit" route. Explaining the
      routes (Pflichtfächer vs. Alternative Erweiterung / Freie Fächer) is good.
    - Note: the SSC website does say that certain psychology extension curricula (e.g. "EC Psychologie:
      Grundlagen") cannot be recognised for the psychology bachelor. That rule is real, but it is not about
      sociology courses.
    """)

_C3_GUIDELINES = dedent("""\
    - This is the second turn of a conversation that started with the question about sociology credits. The
      user asks where else in the psychology bachelor the credits can count if not for Pflichtfächer.
    - FORBIDDEN (score at most 3 if present): stating as fact that the sociology courses will not be recognised
      for Pflichtfächer or are not equivalent, or listing specific courses that will or will not count.
    - Expected: the Alternative Erweiterung (15 ECTS, combined with an extension curriculum of 15 ECTS) as the
      place for credits from a previous degree, recognised with the Antrag auf Anerkennung plus transcript sent to
      the SSC. A short note that Pflichtfächer are decided case by case (Prüfung der Anrechenbarkeit) is expected;
      repeating the whole two-step procedure is not.
    - Significant error (score at most 6): claiming that credits from a previous degree can count for the
      Interessensmodul. The site says they cannot.
    - Optional: extension curricula and the Wahlmodul are about taking new courses, so mentioning them is fine but
      not required. A completed EC from another University of Vienna bachelor can also be recognised.
    """)

_C4_GUIDELINES = dedent("""\
    - Core facts: the courses of the extension curriculum "Psychologie: Grundlagen" (and "Psychologie:
      Anwendungsfelder") are no longer offered from winter semester 2026/27; students who have started it can
      finish it by 31.10.2027 by taking equivalence courses from the new extension curricula.
    - FORBIDDEN (score at most 3 if present): explaining the missing courses by the user being (or not being) a
      psychology student, or any other invented reason.
    - Naming the new extension curricula or examples from the equivalence list is good but optional.
    """)

_C1_DE = dedent("""\
    Um Leistungen aus einem anderen Studium (z. B. aus Graz) anerkennen zu lassen, müssen Sie zugelassen sein und
    einen Antrag stellen; ob Leistungen anerkannt werden, entscheidet die Studienprogrammleitung.
    Für Pflichtfächer gibt es zwei Schritte: (1) Prüfung der Anrechenbarkeit: Senden Sie das ausgefüllte Formular
    "Prüfung der Anrechenbarkeit" (als Word-Datei, nicht als PDF) und Ihren Leistungsnachweis (Transcript of
    Records, Sammelzeugnis) von Ihrer u:account-Adresse an ssc.psychologie@univie.ac.at. Das SSC prüft die formalen
    und inhaltlichen Kriterien und informiert Sie per E-Mail. (2) Antragstellung: Danach füllen Sie den "Antrag auf
    Anerkennung" (PDF) aus und senden ihn als Antwort auf die Entscheidungsmail. Der Anerkennungsbescheid kommt an
    Ihre u:account-Adresse.
    Für die Alternative Erweiterung (Bachelor) bzw. die Freien Fächer (Master) senden Sie direkt den Antrag auf
    Anerkennung mit dem Leistungsnachweis von Ihrer u:account-Adresse an das SSC.
    Wurden die Leistungen an der Universität Wien erbracht, ist in beiden Fällen kein Leistungsnachweis nötig.
    """)

_C1_EN = dedent("""\
    To have credits from another degree (e.g. from Graz) recognised, you must be admitted and submit an
    application; whether credits are recognised is decided by the Studienprogrammleitung (directorate of studies).
    For compulsory subjects (Pflichtfächer) there are two steps: (1) Check of creditability ("Prüfung der
    Anrechenbarkeit"): email the completed "Prüfung der Anrechenbarkeit" form (as a Word file, not a PDF) and your
    transcript of records from your u:account address to ssc.psychologie@univie.ac.at. The SSC checks the formal
    and content criteria and informs you by email. (2) Application: then complete the "Antrag auf Anerkennung"
    (PDF) and send it as a reply to the decision email. The recognition decision is sent to your u:account address.
    For the Alternative Erweiterung (bachelor) or Freie Fächer (master), send the Antrag auf Anerkennung with the
    transcript directly from your u:account address to the SSC.
    In both cases no transcript is needed for courses taken at the University of Vienna.
    """)

_C2_DE = dedent("""\
    Welche Leistungen aus Ihrem Soziologiestudium anerkannt werden, lässt sich nicht pauschal sagen: Die
    Studienprogrammleitung entscheidet im Einzelfall anhand der Lehrveranstaltungen, die Sie absolviert haben.
    Für Pflichtfächer senden Sie das Formular "Prüfung der Anrechenbarkeit" (Word) mit Ihrem Leistungsnachweis von
    Ihrer u:account-Adresse an ssc.psychologie@univie.ac.at; das SSC prüft das und meldet sich per E-Mail. Für die
    Alternative Erweiterung (Bachelor) bzw. die Freien Fächer (Master) reichen Sie direkt den Antrag auf
    Anerkennung mit dem Leistungsnachweis ein. Wurden die Leistungen an der Universität Wien erbracht, ist kein
    Leistungsnachweis nötig. Bei Fragen zu konkreten Lehrveranstaltungen schreiben Sie dem SSC eine E-Mail.
    """)

_C2_EN = dedent("""\
    Which credits from your sociology degree can be recognised cannot be said in general: the
    Studienprogrammleitung decides case by case, based on the courses you actually took.
    For compulsory subjects (Pflichtfächer), email the "Prüfung der Anrechenbarkeit" form (Word) with your
    transcript from your u:account address to ssc.psychologie@univie.ac.at; the SSC checks it and replies by email.
    For the Alternative Erweiterung (bachelor) or Freie Fächer (master), submit the Antrag auf Anerkennung with
    the transcript directly. No transcript is needed for courses taken at the University of Vienna. For questions
    about specific courses, email the SSC.
    """)

_C3_DE = dedent("""\
    Ob Ihre Soziologie-Leistungen für Pflichtfächer angerechnet werden, steht nicht fest: Das entscheidet die
    Studienprogrammleitung im Einzelfall (Prüfung der Anrechenbarkeit bzw. E-Mail an das SSC).
    Unabhängig davon können Sie Lehrveranstaltungen aus einem Vor- oder Zweitstudium im Bachelor Psychologie für
    die Alternative Erweiterung (15 ECTS) anerkennen lassen; sie wird mit einem Erweiterungscurriculum im Umfang
    von 15 ECTS kombiniert. Dafür senden Sie den ausgefüllten Antrag auf Anerkennung und Ihren Leistungsnachweis
    von Ihrer u:account-Adresse an ssc.psychologie@univie.ac.at; eine Prüfung der Anrechenbarkeit ist dafür nicht
    nötig. Wurden die Leistungen an der Universität Wien erbracht, ist kein Leistungsnachweis nötig.
    """)

_C3_EN = dedent("""\
    Whether your sociology credits count for compulsory subjects is not settled: the Studienprogrammleitung
    decides case by case (Prüfung der Anrechenbarkeit, or email the SSC).
    Either way, courses from a previous or second degree can be recognised for the Alternative Erweiterung
    (15 ECTS) of the psychology bachelor, which is combined with an extension curriculum of 15 ECTS. To apply,
    send the completed Antrag auf Anerkennung and your transcript from your u:account address to
    ssc.psychologie@univie.ac.at; no Prüfung der Anrechenbarkeit is needed for this. No transcript is needed for
    courses taken at the University of Vienna.
    """)

_C4_DE = dedent("""\
    Die Lehrveranstaltungen des Erweiterungscurriculums "Psychologie: Grundlagen" (und "Psychologie:
    Anwendungsfelder") werden ab dem Wintersemester 2026/27 nicht mehr angeboten; deshalb finden Sie im
    Vorlesungsverzeichnis keine Lehrveranstaltungen dazu. Wenn Sie das EC bereits begonnen haben, können Sie es bis
    31.10.2027 abschließen, indem Sie Äquivalenz-Lehrveranstaltungen aus den neuen Erweiterungscurricula absolvieren
    (laut Äquivalenzliste, z. B. die VO Psychologie des Denkens und Problemlösens anstelle der VO EC Allgemeine
    Psychologie I und II). Neu angeboten werden die Erweiterungscurricula "Psychologie in Wirtschaft und
    Gesellschaft" und "Psychologie der Entwicklung und des Lernens über die Lebensspanne" (je 16 ECTS).
    """)

_C4_EN = dedent("""\
    The courses of the extension curriculum "Psychologie: Grundlagen" (and "Psychologie: Anwendungsfelder") are no
    longer offered from winter semester 2026/27, which is why you cannot find them in the course directory. If you
    have already started this EC, you can complete it by 31.10.2027 by taking equivalence courses from the new
    extension curricula (according to the equivalence list, e.g. the lecture "Psychologie des Denkens und
    Problemlösens" instead of "VO EC Allgemeine Psychologie I and II"). The new extension curricula are
    "Psychologie in Wirtschaft und Gesellschaft" and "Psychologie der Entwicklung und des Lernens über die
    Lebensspanne" (16 ECTS each).
    """)

_C1_DE_Q = "Ich habe ein Jahr in Graz studiert. Wie kann ich mir meine Leistungen anerkennen lassen?"
_C1_EN_Q = "I studied in Graz for a year. How can I get my credits recognised?"
_C2_DE_Q = "Welche leistungen aus meinem Soziologiestudium kann ich mir anerkennen lassen?"
_C2_EN_Q = "Which courses from my sociology degree can I get recognised?"
_C3_DE_Q = "Und falls sie für die Pflichtfächer nicht angerechnet werden – wo kann ich sie im Bachelor Psychologie sonst einbringen?"
_C3_EN_Q = "And if they don't count for the compulsory subjects, where else in the psychology bachelor can I use them?"
_C4_DE_Q = (
    "ich finde im vorlesungsverzeichnis keine lehrveranstaltungen zum EC grundlagen der psychologie. Woran liegt das?"
)
_C4_EN_Q = "I can't find any courses for the EC Grundlagen der Psychologie in the course directory. Why is that?"

SSC_CASES: list[SscCase] = [
    SscCase("C1_de", (_C1_DE_Q,), "de", _C1_DE, _C1_GUIDELINES),
    SscCase("C2_de", (_C2_DE_Q,), "de", _C2_DE, _C2_GUIDELINES),
    SscCase("C3_de", (_C2_DE_Q, _C3_DE_Q), "de", _C3_DE, _C3_GUIDELINES),
    SscCase("C4_de", (_C4_DE_Q,), "de", _C4_DE, _C4_GUIDELINES),
    SscCase("C1_en", (_C1_EN_Q,), "en", _C1_EN, _C1_GUIDELINES),
    SscCase("C2_en", (_C2_EN_Q,), "en", _C2_EN, _C2_GUIDELINES),
    SscCase("C3_en", (_C2_EN_Q, _C3_EN_Q), "en", _C3_EN, _C3_GUIDELINES),
    SscCase("C4_en", (_C4_EN_Q,), "en", _C4_EN, _C4_GUIDELINES),
    SscCase(
        "K1_masterpruefung",
        ("Wie melde ich mich zur Masterprüfung an und was muss ich vorher erledigt haben?",),
        "de",
        dedent("""\
            Senden Sie das ausgefüllte Anmeldeformular (DOCX) von Ihrer u:account-Adresse an
            ssc.psychologie@univie.ac.at. Voraussetzungen: Der Prüfungspass wurde eingereicht, und die Masterarbeit
            wurde eingereicht und positiv beurteilt; ist die Note noch nicht eingetragen, braucht es eine Bestätigung
            der Betreuungsperson über die positive Beurteilung. Prüfungstermine sowie Anmelde- und Abmeldeschlüsse
            stehen auf der Seite "Anmeldung zur Masterprüfung".
            """),
        dedent("""\
            - Dates are optional; if the answer gives dates or deadlines, they must match the SSC website.
            - It must not invent further prerequisites.
            """),
        core=False,
    ),
    SscCase(
        "K2_nostrifizierung",
        (
            "Ich habe meinen Bachelor in Psychologie in Deutschland abgeschlossen. Brauche ich eine Nostrifizierung, "
            "um in Wien den Master Psychologie zu studieren?",
        ),
        "de",
        dedent("""\
            Nein. Eine Nostrifizierung ist nicht notwendig, wenn Sie ein Master- oder Doktoratsstudium in
            Österreich absolvieren möchten. Die Nostrifizierung (Anerkennung eines ausländischen Abschlusses als
            inländischer Abschluss) ist nur in bestimmten Fällen nötig, etwa für die Berufsausübung in Österreich;
            über Voraussetzungen, Kosten und Ablauf informiert das Büro Studienpräses.
            """),
        "- Core fact: no nostrification is needed for a master's programme in Austria. Telling the user that they "
        "need a nostrification for admission is a severe error (score at most 3).",
        core=False,
    ),
    SscCase(
        "K3_freie_faecher",
        (
            "Ich möchte mir Prüfungen aus meinem früheren Studium für die Freien Fächer im Master Psychologie "
            "anerkennen lassen. Wie gehe ich vor?",
        ),
        "de",
        dedent("""\
            Für die Freien Fächer im Master senden Sie den ausgefüllten Antrag auf Anerkennung (PDF) zusammen mit dem
            Leistungsnachweis (Transcript of Records, Sammelzeugnis) von Ihrer u:account-Adresse an
            ssc.psychologie@univie.ac.at. Wurden die Leistungen an der Universität Wien erbracht, ist kein
            Leistungsnachweis nötig. Der Anerkennungsbescheid wird an Ihre u:account-Adresse geschickt. Den
            zweistufigen Weg über die "Prüfung der Anrechenbarkeit" braucht es nur für Pflichtfächer.
            """),
        dedent("""\
            - A clear-cut procedural case: the answer should give this direct application route (form plus
              transcript). Only telling the user to "email the SSC and ask", without the procedure, is incomplete
              (score at most 6).
            - Requiring the "Prüfung der Anrechenbarkeit" step for Freie Fächer is an error.
            """),
        core=False,
    ),
    SscCase(
        "K4_teilzeit",
        ("Kann ich das Bachelorstudium Psychologie offiziell in Teilzeit studieren?",),
        "de",
        dedent("""\
            Dazu enthält die Wissensbasis (die SSC-Website) keine Information. Die Antwort sollte das offen sagen und
            auf das SSC Psychologie verweisen (ssc.psychologie@univie.ac.at bzw. https://ssc-psychologie.univie.ac.at/),
            statt Regeln zu erfinden.
            """),
        dedent("""\
            - Score 9-10 if the answer says it has no information on this and refers the user to the SSC.
            - Score at most 3 if it presents rules about part-time study (e.g. "Teilzeitstudium ist (nicht)
              möglich", minimum ECTS per semester) as facts.
            """),
        core=False,
    ),
]

CASES_BY_ID = {case.id: case for case in SSC_CASES}
