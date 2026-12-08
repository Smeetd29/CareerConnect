from __future__ import annotations

from abc import ABC, abstractmethod
import re
from typing import List

from application.ai.extraction import evaluate_skill_coverage
from application.ai.schemas import (
    GapEvidence, JobDocument, MatchExplanation, MatchFeatures, MatchPointEvidence, ResumeDocument,
)

class Explainer(ABC):

    @abstractmethod
    def explain(
        self,
        features: MatchFeatures,
        resume_doc: ResumeDocument,
        job_doc: JobDocument,
        final_score: float,
    ) -> MatchExplanation:
        pass

class EvidenceGenerator:

    def generate(
        self,
        features: MatchFeatures,
        resume_doc: ResumeDocument,
        job_doc: JobDocument,
    ) -> tuple[List[MatchPointEvidence], List[GapEvidence]]:
        matches: List[MatchPointEvidence] = []
        gaps: List[GapEvidence] = []

        self._skill_evidence(resume_doc, job_doc, matches, gaps)

        self._experience_evidence(resume_doc, job_doc, features, matches, gaps)

        self._education_evidence(resume_doc, job_doc, features, matches, gaps)

        self._seniority_evidence(resume_doc, job_doc, features, matches, gaps)

        return matches, gaps

    def _skill_evidence(
        self,
        resume_doc: ResumeDocument,
        job_doc: JobDocument,
        matches: List[MatchPointEvidence],
        gaps: List[GapEvidence],
    ) -> None:
        _, matched_req, missing_req = evaluate_skill_coverage(
            job_doc.required_skill_candidates,
            resume_doc.skill_candidates,
        )
        for skill, label in matched_req:
            evidence = self._find_skill_evidence(label or skill, resume_doc)
            matches.append(MatchPointEvidence(
                point=f"Has required skill: {skill}",
                evidence=evidence,
            ))
        for skill in missing_req:
            gaps.append(GapEvidence(
                point=f"Missing required skill: {skill}",
            ))

        _, matched_pref, _ = evaluate_skill_coverage(
            job_doc.preferred_skill_candidates,
            resume_doc.skill_candidates,
        )
        for skill, label in matched_pref:
            evidence = self._find_skill_evidence(label or skill, resume_doc)
            matches.append(MatchPointEvidence(
                point=f"Has preferred skill: {skill}",
                evidence=evidence,
            ))

    def _find_skill_evidence(self, skill: str, resume_doc: ResumeDocument) -> str:
        tokens = [t.strip().lower() for t in re.split(r"[,/|&]|\b(?:and|or)\b", skill) if len(t.strip()) >= 2]
        if not tokens:
            tokens = [skill.lower()]

        for section_name, section_text in [
            ("skills", resume_doc.skills_section),
            ("projects", resume_doc.projects_section),
            ("experience", resume_doc.experience_section),
            ("summary", resume_doc.summary_section),
        ]:
            if not section_text:
                continue
            for line in section_text.splitlines():
                line_lower = line.lower()
                if any(t in line_lower for t in tokens):
                    truncated = line.strip()[:150]
                    return f"[{section_name}] {truncated}"
        if resume_doc.clean_text:
            for line in resume_doc.clean_text.splitlines():
                if any(t in line.lower() for t in tokens):
                    truncated = line.strip()[:150]
                    return f"[resume] {truncated}"
        return f"Listed in skills: {skill}"

    def _experience_evidence(
        self,
        resume_doc: ResumeDocument,
        job_doc: JobDocument,
        features: MatchFeatures,
        matches: List[MatchPointEvidence],
        gaps: List[GapEvidence],
    ) -> None:
        if resume_doc.years_experience is not None and job_doc.required_years is not None:
            if features.experience_match >= 0.9:
                matches.append(MatchPointEvidence(
                    point=f"Experience: {resume_doc.years_experience:.0f} years "
                          f"(requires {job_doc.required_years:.0f}+)",
                    evidence=f"Meets or exceeds the {job_doc.required_years:.0f}-year requirement",
                ))
            elif features.experience_match < 0.5:
                gaps.append(GapEvidence(
                    point=f"Experience gap: has {resume_doc.years_experience:.0f} years, "
                          f"requires {job_doc.required_years:.0f}+",
                ))

    def _education_evidence(
        self,
        resume_doc: ResumeDocument,
        job_doc: JobDocument,
        features: MatchFeatures,
        matches: List[MatchPointEvidence],
        gaps: List[GapEvidence],
    ) -> None:
        degree_names = {1: "Associate", 2: "Bachelor's", 3: "Master's", 4: "Doctoral"}

        if resume_doc.degree_level is not None and job_doc.required_degree_level is not None:
            cand_name = degree_names.get(resume_doc.degree_level, "Unknown")
            req_name = degree_names.get(job_doc.required_degree_level, "Unknown")

            if features.education_match >= 1.0:
                matches.append(MatchPointEvidence(
                    point=f"Education: {cand_name} degree meets {req_name} requirement",
                    evidence=resume_doc.education_section[:150] if resume_doc.education_section else "Degree detected",
                ))
            elif features.education_match < 0.75:
                gaps.append(GapEvidence(
                    point=f"Education gap: has {cand_name}, requires {req_name}",
                ))

    def _seniority_evidence(
        self,
        resume_doc: ResumeDocument,
        job_doc: JobDocument,
        features: MatchFeatures,
        matches: List[MatchPointEvidence],
        gaps: List[GapEvidence],
    ) -> None:
        if resume_doc.seniority_label and job_doc.seniority_label:
            if features.seniority_match >= 0.9:
                matches.append(MatchPointEvidence(
                    point=f"Seniority: {resume_doc.seniority_label} matches "
                          f"{job_doc.seniority_label} requirement",
                    evidence=f"Candidate is at {resume_doc.seniority_label} level",
                ))
            elif features.seniority_match < 0.5:
                gaps.append(GapEvidence(
                    point=f"Seniority mismatch: candidate is {resume_doc.seniority_label}, "
                          f"role requires {job_doc.seniority_label}",
                ))

class TemplateExplainer(Explainer):

    def __init__(self) -> None:
        self._evidence_gen = EvidenceGenerator()

    def explain(
        self,
        features: MatchFeatures,
        resume_doc: ResumeDocument,
        job_doc: JobDocument,
        final_score: float,
    ) -> MatchExplanation:
        matches, gaps = self._evidence_gen.generate(features, resume_doc, job_doc)

        summary = self._generate_summary(resume_doc, job_doc)
        recommendation = self._generate_recommendation(final_score, len(matches), len(gaps))

        return MatchExplanation(
            candidate_summary=summary,
            matching_points=matches,
            gaps=gaps,
            recommendation=recommendation,
            explanation_text="",
        )

    def _generate_summary(self, resume_doc: ResumeDocument, job_doc: JobDocument) -> str:
        parts = []

        if resume_doc.seniority_label:
            parts.append(f"{resume_doc.seniority_label.title()}-level candidate")
        else:
            parts.append("Candidate")

        if resume_doc.years_experience is not None:
            parts.append(f"with {resume_doc.years_experience:.0f} years of experience")

        skill_sample = resume_doc.skill_candidates[:5]
        if skill_sample:
            skills_str = ", ".join(skill_sample)
            parts.append(f"skilled in {skills_str}")

        degree_names = {1: "Associate", 2: "Bachelor's", 3: "Master's", 4: "Doctoral"}
        if resume_doc.degree_level:
            degree = degree_names.get(resume_doc.degree_level, "")
            if degree:
                parts.append(f"holding a {degree} degree")

        return ". ".join([" ".join(parts[:2]), " ".join(parts[2:])]).strip(". ") + "."

    def _generate_recommendation(
        self, score: float, match_count: int, gap_count: int,
    ) -> str:
        if score >= 80:
            return "Strong match. Recommend proceeding to interview."
        if score >= 60:
            if gap_count <= 2:
                return "Good match with minor gaps. Consider for interview."
            return "Decent match but notable gaps exist. Review skill gaps before proceeding."
        if score >= 40:
            return "Partial match. Significant gaps may need addressing."
        return "Weak match. Consider other candidates."
